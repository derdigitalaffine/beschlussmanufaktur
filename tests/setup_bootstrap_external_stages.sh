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
  'compose version'|'info'|'ps -aq --filter label=com.docker.compose.project=beschlussmanufaktur'|*' config --quiet'|*' ps --all --services'|*' build'|*' build backup-tools') exit 0 ;;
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
