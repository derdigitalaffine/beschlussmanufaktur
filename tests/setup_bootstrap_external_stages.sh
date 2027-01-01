#!/usr/bin/env bash
set -Eeuo pipefail
# Exercise the real CLI and Compose command ordering without Docker or external
# services. Use synthetic values and do not print the generated environment.
export LC_ALL=C.UTF-8
repo="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
cd "$repo"
export BM_TRACE="$work/trace"
export BM_SCENARIO=configuration
mkdir "$work/bin"
fail() { printf 'External setup stage test (%s): %s\n' "$BM_SCENARIO" "$*" >&2; exit 1; }
cat > "$work/bin/docker" <<'STUB'
#!/usr/bin/env bash
set -eu
printf '%s\n' "$*" >>"$BM_TRACE"
case "$*" in
  'ps -aq --filter label=com.docker.compose.project=beschlussmanufaktur')
    case "$BM_SCENARIO" in
      host-list-error) exit 22 ;;
      other-zone-stopped) printf '%s\n' synthetic-stopped-internal-container ;;
    esac
    exit 0 ;;
  *' ps --all --services')
    case "$BM_SCENARIO" in
      project-list-error) exit 23 ;;
      own-zone-stopped) printf '%s\n' protected-db public-db protected ;;
    esac
    exit 0 ;;
  'compose version'|'info'|*' config --quiet'|*' build'|*' build backup-tools') exit 0 ;;
  *' up -d --wait protected-db public-db') [[ "$BM_SCENARIO" != db-start ]] || exit 35 ;;
  *' up -d --wait --no-build') [[ "$BM_SCENARIO" != app-start ]] || exit 36 ;;
  *' run --rm -T --no-deps protected python manage.py migrate --noinput') [[ "$BM_SCENARIO" != protected-migrate ]] || exit 31 ;;
  *' run --rm -T --no-deps public python manage.py migrate --noinput') [[ "$BM_SCENARIO" != public-migrate ]] || exit 32 ;;
  *' exec -T protected python -c '*) [[ "$BM_SCENARIO" != protected-ready ]] || exit 33 ;;
  *' exec -T public python -c '*) [[ "$BM_SCENARIO" != public-ready ]] || exit 34 ;;
  *) exit 98 ;;
esac
STUB
chmod 700 "$work/bin/docker"
export PATH="$work/bin:$PATH"
envfile="$work/config for external.env"
printf '\n\n\nn\n\n' | bash setup.sh --stack external --env-file "$envfile" --config-only >"$work/config.log" 2>&1
cp "$envfile" "$work/snapshot"
# Invalid late validation input must not publish a final .env. Both
# invalid drafts and the corrected config-only run must never reach Docker.
BM_SCENARIO=draft-validation
export BM_SCENARIO
: >"$BM_TRACE"
staged="$work/staged external.env"
# Synthetic fixture values only; never output their contents.
synthetic_a="$(printf 'a%.0s' {1..40})"
synthetic_b="$(printf 'b%.0s' {1..40})"
synthetic_source=00000000-0000-4000-8000-000000000001
for case_name in invalid-uuid short-key; do
  source="$synthetic_source" key="$synthetic_a"
  if [[ "$case_name" == invalid-uuid ]]; then
    source=not-a-uuid
    diagnostic='EXCHANGE_SOURCE muss eine UUID sein'
  else
    key=short-synthetic-key
    diagnostic='Wert fehlt oder ist zu kurz: EXCHANGE_PROTECTED_KEY'
  fi
  rc=0
  printf '\n\n\nj\n%s\n%s\n%s\n\n' "$source" "$key" "$synthetic_b" |
    bash setup.sh --stack external --env-file "$staged" --config-only >"$work/staged-$case_name.log" 2>&1 || rc=$?
  [[ "$rc" == 1 && ! -e "$staged" && ! -L "$staged" ]] || fail 'late invalid draft published a final file'
  grep -Fq "$diagnostic" "$work/staged-$case_name.log" || fail 'missing original validation diagnostic'
  grep -Fq 'Keine endgültige .env angelegt' "$work/staged-$case_name.log" || fail 'missing draft diagnostic'
  ! compgen -G "$work/.bm-setup.*" >/dev/null || fail 'temporary draft remains'
done
printf '\n\n\nj\n%s\n%s\n%s\n\n' "$synthetic_source" "$synthetic_a" "$synthetic_b" |
  bash setup.sh --stack external --env-file "$staged" --config-only >"$work/staged-valid.log" 2>&1
[[ "$(stat -c '%a' "$staged")" == 600 ]] || fail 'corrected draft mode'
[[ "$(grep -c 'Konfiguration geprüft;' "$work/staged-valid.log")" == 1 ]] || fail 'duplicate success message'
hash="$(sha256sum "$staged")"
bash setup.sh --stack external --env-file "$staged" --config-only >"$work/staged-reuse.log" 2>&1
[[ "$(sha256sum "$staged")" == "$hash" ]] || fail 'valid config changed on reuse'
mkdir "$work/no-docker"
for tool in bash python3 dirname rm; do ln -s "$(command -v "$tool")" "$work/no-docker/$tool"; done
PATH="$work/no-docker" bash setup.sh --stack external --env-file "$staged" --check >"$work/staged-check.log" 2>&1
[[ "$(sha256sum "$staged")" == "$hash" ]] || fail 'check modified configuration'
[[ ! -s "$BM_TRACE" ]] || fail 'Docker accessed during configuration'
existing="$work/existing invalid external.env"
printf "BM_SETUP_STACK='external'\n" >"$existing"
chmod 600 "$existing"
existing_hash="$(sha256sum "$existing")"
rc=0
bash setup.sh --stack external --env-file "$existing" --config-only >"$work/staged-existing.log" 2>&1 || rc=$?
[[ "$rc" == 1 && "$(sha256sum "$existing")" == "$existing_hash" ]] || fail 'invalid existing file changed'
[[ ! -s "$BM_TRACE" ]] || fail 'Docker accessed for invalid existing config'
python3 - "$staged" "$work" <<'PY'
from pathlib import Path
import sys
config=Path(sys.argv[1]).read_text()
logs="\n".join(p.read_text() for p in Path(sys.argv[2]).glob("staged-*.log"))
for line in config.splitlines():
    name, value=line.split("=", 1)
    if name in {"PROTECTED_SECRET_KEY","PUBLIC_SECRET_KEY","PROTECTED_DB_PASSWORD","PUBLIC_DB_PASSWORD",
                "PROTECTED_DATA_ENCRYPTION_KEY","TLS_EXTERNAL_AGENT_KEY","EXCHANGE_PROTECTED_KEY","EXCHANGE_PUBLIC_KEY"}:
        assert value[1:-1] not in logs, "secret output in staged configuration"
assert "short-synthetic-key" not in logs, "synthetic input exposed"
PY
unset synthetic_a synthetic_b key
printf 'staged-external: 2 rejected drafts absent, corrected 0600, byte-stable reuse/check, existing invalid unchanged, no Docker.\n'
BM_SCENARIO=configuration
export BM_SCENARIO
# Existing installations (including stopped containers) and uncertainty
# about their existence must stop before any mutating Docker command.
for spec in \
  'host-list-error|Die andere Betriebszone konnte nicht geprüft werden|host' \
  'other-zone-stopped|Andere Betriebszone auf demselben Docker-Host erkannt|host' \
  'project-list-error|Bestehende Dienste konnten nicht geprüft werden|project' \
  'own-zone-stopped|Bereits vorhandener Dienst erkannt (protected)|project'; do
  IFS='|' read -r BM_SCENARIO message stop_at <<<"$spec"
  export BM_SCENARIO
  : >"$BM_TRACE"
  rc=0
  printf 'j\nj\n' | env SMTP_HOST=mail.example.invalid SMTP_FROM=setup@example.invalid \
    bash setup.sh --stack external --env-file "$envfile" >"$work/run.log" 2>&1 || rc=$?
  [[ "$rc" == 1 ]] || fail "expected preflight exit 1, got $rc"
  grep -Fq "$message" "$work/run.log" || fail 'missing diagnostic'
  # Only the read-only commands below are permitted. In particular a build
  # must not start even if a later deployment stage would eventually fail.
  sed -E 's#^compose .* -f [^ ]+ (config --quiet|ps --all --services)$#compose \1#' "$BM_TRACE" >"$work/actual"
  {
    printf '%s\n' 'compose version' 'info' 'compose config --quiet'
    printf '%s\n' 'ps -aq --filter label=com.docker.compose.project=beschlussmanufaktur'
    if [[ "$stop_at" == project ]]; then
      printf '%s\n' 'compose ps --all --services'
    fi
  } >"$work/expected"
  cmp -s "$work/expected" "$work/actual" || fail 'unexpected command after failed inventory check'
  cmp -s "$envfile" "$work/snapshot" || fail 'configuration changed'
  printf '%s -> %s (nur Preflight)\n' "$BM_SCENARIO" "$rc"
done
stages=(
  'up -d --wait protected-db public-db'
  'run --rm -T --no-deps protected python manage.py migrate --noinput'
  'run --rm -T --no-deps public python manage.py migrate --noinput'
  'up -d --wait --no-build'
  'exec -T protected python -c'
  'exec -T public python -c'
)
stage_order() {
  sed -nE 's#^.*-f [^ ]+ (up -d --wait .*|run --rm -T .*|exec -T .*)$#\1#p' "$BM_TRACE" | sed -E 's/(python -c).*$/\1/'
}
for spec in 'db-start:35:1' 'protected-migrate:31:2' 'public-migrate:32:3' 'app-start:36:4' 'protected-ready:33:5' 'public-ready:34:6' 'success:0:6'; do
  IFS=: read -r BM_SCENARIO expected stage_count <<<"$spec"
  export BM_SCENARIO
  : >"$BM_TRACE"
  rc=0
  printf 'j\nj\n' | env SMTP_HOST=mail.example.invalid SMTP_FROM=setup@example.invalid bash setup.sh --stack external --env-file "$envfile" >"$work/run.log" 2>&1 || rc=$?
  [[ "$rc" == "$expected" ]] || fail "expected exit $expected, got $rc"
  printf '%s\n' "${stages[@]:0:stage_count}" >"$work/expected"
  stage_order >"$work/actual"
  cmp -s "$work/expected" "$work/actual" || fail "unexpected deployment stage order"
  if [[ "$rc" == 0 ]]; then
    grep -Fq 'erfolgreich gestartet' "$work/run.log"
    grep -Fq 'KEINE Produktiv-' "$work/run.log"
  else
    grep -Fq "(Docker-Exitcode $rc)" "$work/run.log"
    grep -Fq 'ps --all' "$work/run.log"
    if grep -Fq 'erfolgreich gestartet' "$work/run.log"; then
      fail 'reported success after a failed deployment stage'
    fi
  fi
  cmp -s "$envfile" "$work/snapshot" || fail "configuration changed"
  if grep -Eq 'manage.py bootstrap|down -v|backup.py backup' "$BM_TRACE"; then
    fail 'unexpected first-account, destructive or backup operation'
  fi
  printf '%s -> %s (%s Stufen)\n' "$BM_SCENARIO" "$rc" "$stage_count"
done
