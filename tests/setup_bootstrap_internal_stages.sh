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
if [[ "$BM_TEST_SCENARIO" == draft-validation ]]; then step unexpected-docker; exit 98; fi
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
# A late validation failure must not publish the temporary private config.
# The same target can be corrected by a normal fresh guided run without Docker.
BM_TEST_SCENARIO=draft-validation
export BM_TEST_SCENARIO
: >"$BM_TEST_STAGES"
staged="$work/staged internal.env"
bad_label="$(printf 'a%.0s' {1..64})"
rc=0
printf '\n\n\nn\nj\nhttps://%s.example.invalid\n\n\n\n' "$bad_label" |
  bash setup.sh --stack internal --env-file "$staged" --config-only >"$work/staged-invalid.log" 2>&1 || rc=$?
[[ "$rc" == 1 && ! -e "$staged" && ! -L "$staged" ]] || fail 'late invalid draft published a final file'
grep -Fq 'Unsicherer HTTPS-Origin: EXCHANGE_PROTECTED_URL' "$work/staged-invalid.log" || fail 'missing original validation message'
grep -Fq 'Keine endgültige .env angelegt' "$work/staged-invalid.log" || fail 'missing draft diagnostic'
! compgen -G "$work/.bm-setup.*" >/dev/null || fail 'temporary draft remains'
printf '\n\n\nn\nj\n\n\n\n\n' |
  bash setup.sh --stack internal --env-file "$staged" --config-only >"$work/staged-valid.log" 2>&1
[[ "$(stat -c '%a' "$staged")" == 600 ]] || fail 'corrected draft mode'
[[ "$(grep -c 'Konfiguration geprüft;' "$work/staged-valid.log")" == 1 ]] || fail 'duplicate success message'
hash="$(sha256sum "$staged")"
bash setup.sh --stack internal --env-file "$staged" --config-only >"$work/staged-reuse.log" 2>&1
[[ "$(sha256sum "$staged")" == "$hash" ]] || fail 'valid configuration changed on reuse'
# Explicit no-Docker check using a small PATH containing only required tools.
mkdir "$work/no-docker"
for tool in bash python3 dirname rm; do ln -s "$(command -v "$tool")" "$work/no-docker/$tool"; done
PATH="$work/no-docker" bash setup.sh --stack internal --env-file "$staged" --check >"$work/staged-check.log" 2>&1
[[ "$(sha256sum "$staged")" == "$hash" ]] || fail 'check modified configuration'
[[ ! -s "$BM_TEST_STAGES" ]] || fail 'Docker accessed during configuration'
existing="$work/existing invalid internal.env"
printf "BM_SETUP_STACK='internal'\n" >"$existing"
chmod 600 "$existing"
existing_hash="$(sha256sum "$existing")"
rc=0
bash setup.sh --stack internal --env-file "$existing" --config-only >"$work/staged-existing.log" 2>&1 || rc=$?
[[ "$rc" == 1 && "$(sha256sum "$existing")" == "$existing_hash" ]] || fail 'invalid existing file changed'
[[ ! -s "$BM_TEST_STAGES" ]] || fail 'Docker accessed for invalid existing config'
python3 - "$staged" "$work" <<'PY'
from pathlib import Path
import sys
config=Path(sys.argv[1]).read_text()
logs="\n".join(p.read_text() for p in Path(sys.argv[2]).glob("staged-*.log"))
for line in config.splitlines():
    key, value=line.split("=", 1)
    if key in {"DJANGO_SECRET_KEY","POSTGRES_PASSWORD","DATA_ENCRYPTION_KEY","TLS_INTERNAL_AGENT_KEY",
               "EXCHANGE_PROTECTED_KEY","EXCHANGE_PUBLIC_KEY"}:
        assert value[1:-1] not in logs, "secret output in staged configuration"
PY
printf 'staged-internal: rejected draft absent, corrected 0600, byte-stable reuse/check, existing invalid unchanged, no Docker.\n'
BM_TEST_SCENARIO=config
export BM_TEST_SCENARIO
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
