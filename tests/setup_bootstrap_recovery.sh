#!/usr/bin/env bash
# Test CLI exit and Docker command boundaries on a pseudo-TTY, without any real Docker.
set -Eeuo pipefail
cd "$(dirname "$0")/.."
umask 077
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
mkdir "$work/bin"
cat > "$work/bin/docker" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
printf '%s\n' "$*" >> "$BM_TEST_DOCKER_LOG"
if [[ "$*" == "compose version" || "$*" == "info" || "$*" == *" config --quiet" ]]; then exit 0; fi
if [[ "$*" == *" ps --status running --services" ]]; then
  if [[ "$BM_TEST_SCENARIO" != stopped ]]; then printf 'db\n'; fi
  exit 0
fi
if [[ "$*" == *" python manage.py shell -c "* ]]; then
  case "$BM_TEST_SCENARIO" in
    probe-failed) exit 13 ;;
    unknown) printf 'fixture-unknown-status\n' ;;
    truncated) printf 'BM_INITIAL_USER_EXISTS=not-read\n' ;;
    ambiguous) printf 'BM_INITIAL_USER_EXISTS=yes\nBM_INITIAL_USER_EXISTS=no\n' ;;
    repeated) printf 'BM_INITIAL_USER_EXISTS=no\nBM_INITIAL_USER_EXISTS=no\n' ;;
    existing) printf 'fixture-notice\nBM_INITIAL_USER_EXISTS=yes\n' ;;
    account-failed|account-created) printf 'fixture-notice\nBM_INITIAL_USER_EXISTS=no\n' ;;
    *) exit 61 ;;
  esac
  exit 0
fi
if [[ "$*" == *" python manage.py bootstrap" ]]; then
  case "$BM_TEST_SCENARIO" in
    account-failed) exit 17 ;;
    account-created) exit 0 ;;
  esac
fi
exit 61
STUB
chmod 700 "$work/bin/docker"
export PATH="$work/bin:$PATH" BM_TEST_DOCKER_LOG="$work/docker.log"
export BM_TEST_ENV="$work/selected configuration.env"
printf '\n\n\nn\nn\n\n' |
  bash setup.sh --stack internal --env-file "$BM_TEST_ENV" --config-only > "$work/config.log" 2>&1
cp "$BM_TEST_ENV" "$work/snapshot"
run_rejected_case() {
  local scenario="$1" message="$2" inspections="$3" attempts="$4"
  export BM_TEST_SCENARIO="$scenario"
  : > "$BM_TEST_DOCKER_LOG"
  if script -qec 'bash setup.sh --stack internal --initial-user-only --env-file "$BM_TEST_ENV"' /dev/null > "$work/response.log" 2>&1; then
    printf 'Erstkonto-Nachholmodus hätte abbrechen müssen: %s\n' "$scenario" >&2
    exit 1
  fi
  grep -Fq "$message" "$work/response.log"
  [[ "$(grep -cF 'python manage.py shell -c' "$BM_TEST_DOCKER_LOG" || true)" == "$inspections" ]]
  [[ "$(grep -cF 'python manage.py bootstrap' "$BM_TEST_DOCKER_LOG" || true)" == "$attempts" ]]
  ! grep -Eq ' (build|up|down|stop|start|rm|migrate) ' "$BM_TEST_DOCKER_LOG"
  ! grep -Fq 'fixture-unknown-status' "$work/response.log"
  cmp "$BM_TEST_ENV" "$work/snapshot"
}
run_rejected_case stopped 'Die interne Datenbank läuft nicht' 0 0
run_rejected_case probe-failed 'Benutzerstatus konnte nicht ermittelt werden' 1 0
run_rejected_case unknown 'Unbekannter Benutzerstatus' 1 0
run_rejected_case account-failed 'Kontoanlage fehlgeschlagen' 1 1
run_rejected_case truncated 'Unbekannter Benutzerstatus' 1 0
run_rejected_case ambiguous 'Unbekannter Benutzerstatus' 1 0
run_rejected_case repeated 'Unbekannter Benutzerstatus' 1 0

run_success_case() {
  local scenario="$1" message="$2" attempts="$3"
  export BM_TEST_SCENARIO="$scenario"
  : > "$BM_TEST_DOCKER_LOG"
  script -qec 'bash setup.sh --stack internal --initial-user-only --env-file "$BM_TEST_ENV"' /dev/null > "$work/response.log" 2>&1
  grep -Fq "$message" "$work/response.log"
  [[ "$(grep -cF 'python manage.py shell -c' "$BM_TEST_DOCKER_LOG" || true)" == 1 ]]
  [[ "$(grep -cF 'python manage.py bootstrap' "$BM_TEST_DOCKER_LOG" || true)" == "$attempts" ]]
  ! grep -Eq ' (build|up|down|stop|start|rm|migrate) ' "$BM_TEST_DOCKER_LOG"
  ! grep -Fq 'fixture-notice' "$work/response.log"
  cmp "$BM_TEST_ENV" "$work/snapshot"
}
run_success_case existing 'Es existieren bereits Konten' 0
run_success_case account-created 'Verwaltungskonto eingerichtet' 1
printf 'Neun Erstkonto-Statusfälle ohne Dienststart, Migration oder Änderungen an der Konfigurationsdatei geprüft.\n'
