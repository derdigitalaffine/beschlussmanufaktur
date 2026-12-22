#!/usr/bin/env bash
# Verify the actual interactive installer entry point using only a fake Docker.
set -Eeuo pipefail
export LC_ALL=C.UTF-8
umask 077
cd "$(dirname -- "${BASH_SOURCE[0]}")/.."
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
mkdir "$work/bin"
export BM_TEST_STAGES="$work/stages" BM_TEST_SCENARIO=config
cat > "$work/bin/docker" <<'STUB'
#!/usr/bin/env bash
set -eu
step() { printf '%s\n' "$1" >>"$BM_TEST_STAGES"; }
case "$*" in
  'compose version'|'info'|'ps -aq --filter label=com.docker.compose.project=beschlussmanufaktur-external'|*' config --quiet'|*' ps --all --services') exit 0 ;;
  *' build') step build; [[ "$BM_TEST_SCENARIO" != build ]] || exit 29 ;;
  *' build backup-tools') step backup-build; [[ "$BM_TEST_SCENARIO" != backup-build ]] || exit 30 ;;
  *' up -d --wait db') step db; [[ "$BM_TEST_SCENARIO" != database ]] || exit 31 ;;
  *' run --rm -T --no-deps backend python manage.py migrate --noinput') step migrate; [[ "$BM_TEST_SCENARIO" != migration ]] || exit 32 ;;
  *' run --rm -T --no-deps backend python manage.py shell -c '*)
    step account-status
    case "$BM_TEST_SCENARIO" in
      account-error) exit 33 ;;
      account-failed|account-created) printf 'BM_INITIAL_USER_EXISTS=no\n' ;;
      *) printf 'BM_INITIAL_USER_EXISTS=yes\n' ;;
    esac
    ;;
  *' run --rm --no-deps backend python manage.py bootstrap') step create-account; [[ "$BM_TEST_SCENARIO" != account-failed ]] || exit 36 ;;
  *' up -d --wait --no-build') step app; [[ "$BM_TEST_SCENARIO" != startup ]] || exit 34 ;;
  *' exec -T backend python -c '*) step ready; [[ "$BM_TEST_SCENARIO" != readiness ]] || exit 35 ;;
  *) step unexpected; exit 98 ;;
esac
STUB
chmod 700 "$work/bin/docker"
export PATH="$work/bin:$PATH"
export config="$work/internal profile.env"
printf '\n\n\nn\nn\n\n' | bash setup.sh --stack internal --env-file "$config" --config-only >"$work/config.log" 2>&1
cp "$config" "$work/snapshot"
stages=(build backup-build db migrate account-status app ready)
fail() { printf 'Interner Bootstrap-Test (%s): %s\n' "$BM_TEST_SCENARIO" "$*" >&2; exit 1; }
for spec in \
  'build|1|1|Ein Dienst-Image konnte nicht gebaut werden' \
  'backup-build|1|2|Das Sicherungs-Image konnte nicht gebaut werden' \
  'database|31|3|Interne Datenbank nicht bereit' \
  'migration|32|4|Migration im Fachsystem fehlgeschlagen' \
  'account-error|1|5|Benutzerstatus konnte nicht ermittelt werden' \
  'account-failed|1|6|Kontoanlage fehlgeschlagen' \
  'startup|34|6|Anwendungsdienste nicht vollständig gestartet' \
  'readiness|35|7|Readiness für Dienst backend fehlgeschlagen' \
  'account-created|0|8|Verwaltungskonto eingerichtet' \
  'success|0|7|Es existieren bereits Konten'; do
  IFS='|' read -r BM_TEST_SCENARIO expected stage_count message <<<"$spec"
  export BM_TEST_SCENARIO
  : >"$BM_TEST_STAGES"
  rc=0
  printf 'j\nj\n' | env SMTP_HOST=mail.example.invalid SMTP_FROM=setup@example.invalid \
    script -qec 'bash setup.sh --stack internal --env-file "$config"' /dev/null >"$work/run.log" 2>&1 || rc=$?
  [[ "$rc" == "$expected" ]] || fail "Ausgang $rc statt $expected"
  expected_stages=("${stages[@]}")
  case "$BM_TEST_SCENARIO" in
    account-failed|account-created)
      expected_stages=("${stages[@]:0:5}" create-account "${stages[@]:5}") ;;
  esac
  printf '%s\n' "${expected_stages[@]:0:stage_count}" >"$work/expected"
  cmp -s "$work/expected" "$BM_TEST_STAGES" || fail 'unerwartete Phase oder falsche Reihenfolge'
  grep -Fq "$message" "$work/run.log" || fail 'erwartete Meldung fehlt'
  if [[ "$rc" == 0 ]]; then
    grep -Fq 'erfolgreich gestartet' "$work/run.log" || fail 'keine Erfolgsmeldung'
    grep -Fq 'KEINE Produktiv-' "$work/run.log" || fail 'Freigabehinweis fehlt'
  elif grep -Fq 'erfolgreich gestartet' "$work/run.log"; then
    fail 'nach einer fehlgeschlagenen Phase wurde Erfolg gemeldet'
  fi
  cmp -s "$config" "$work/snapshot" || fail 'Konfiguration geändert'
  printf '%s -> %s (%s Phasen)\n' "$BM_TEST_SCENARIO" "$rc" "$stage_count"
done

BM_TEST_SCENARIO=no-terminal
export BM_TEST_SCENARIO
: >"$BM_TEST_STAGES"
rc=0
printf 'j\nj\n' | env SMTP_HOST=mail.example.invalid SMTP_FROM=setup@example.invalid \
  bash setup.sh --stack internal --env-file "$config" >"$work/run.log" 2>&1 || rc=$?
[[ "$rc" == 1 && ! -s "$BM_TEST_STAGES" ]] || fail 'ohne Terminal wurde eine Installationsphase erreicht'
grep -Fq 'ein interaktives Terminal erforderlich' "$work/run.log" || fail 'Terminal-Hinweis fehlt'
cmp -s "$config" "$work/snapshot" || fail 'Konfiguration geändert'
printf 'no-terminal -> %s (keine Installationsphase)\n' "$rc"
