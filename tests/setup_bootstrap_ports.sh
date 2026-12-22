#!/usr/bin/env bash
# Configuration generation only; no Docker, write to the checkout or DNS action.
set -Eeuo pipefail
cd "$(dirname "$0")/.."
umask 077
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

internal() {
  local port="$1" path="$2"
  printf 'ris.intern.invalid\n%s\n\nn\nn\n\n' "$port" |
    bash setup.sh --stack internal --env-file "$path" --config-only
}
internal '' "$work/internal.env" > "$work/internal.log" 2>&1
printf '\n\n\nn\n\n' |
  bash setup.sh --stack external --env-file "$work/external.env" --config-only > "$work/external.log" 2>&1
internal '08444' "$work/custom.env" > "$work/custom.log" 2>&1
for env_file in "$work"/{internal,external,custom}.env; do
  [[ "$(grep -c '^HTTP_PORT=' "$env_file")" == 1 ]]
  [[ "$(grep -c '^HTTPS_PORT=' "$env_file")" == 1 ]]
  grep -Fxq "HTTP_PORT='80'" "$env_file"
done
for env_file in "$work"/{internal,external}.env; do
  grep -Fxq "HTTPS_PORT='443'" "$env_file"
done
grep -Fxq "HTTPS_PORT='8444'" "$work/custom.env"
grep -Fxq "APPLICATION_URL='https://ris.intern.invalid:8444'" "$work/custom.env"
grep -Fxq "CSRF_TRUSTED_ORIGINS='https://ris.intern.invalid:8444'" "$work/custom.env"

for collision in 80 00080; do
  if internal "$collision" "$work/rejected.env" > "$work/rejected.log" 2>&1; then
    echo "Fehler: gleicher HTTP- und HTTPS-Port akzeptiert." >&2; exit 1
  fi
  grep -Fq 'kollidiert mit dem bereits vorgesehenen HTTP-Port' "$work/rejected.log"
  [[ ! -e "$work/rejected.env" ]]
done
for invalid in 0 65536; do
  if internal "$invalid" "$work/rejected.env" > "$work/rejected.log" 2>&1; then
    echo "Fehler: ungültiger HTTPS-Port akzeptiert." >&2; exit 1
  fi
  grep -Fq 'Ungültiger HTTPS-Port.' "$work/rejected.log"
  [[ ! -e "$work/rejected.env" ]]
done
echo 'Setup-Portprüfung: eindeutige Schlüssel, dezimale Ports und konsistente Origins.'

# Copy the actual read-only command from both first-time and repeated preparation.
# A quoted path verifies that the hint works without asking the operator to edit it.
env_path="$work/private config.env"
internal '' "$env_path" > "$work/prepared.log" 2>&1
cp "$env_path" "$work/snapshot.env"
bash setup.sh --stack internal --env-file "$env_path" --config-only > "$work/reused.log" 2>&1
for action in prepared reused; do
  expected="$(printf '  bash setup.sh --stack internal --check --env-file %q' "$env_path")"
  grep -Fxq -- "$expected" "$work/$action.log"
  grep -Fq 'aus dem Repository' "$work/$action.log"
  reported="$(grep -Fx -- "$expected" "$work/$action.log")"
  bash -c "$reported" > "$work/check-$action.log" 2>&1
  grep -Fq 'Konfiguration geprüft;' "$work/check-$action.log"
done
cmp "$work/snapshot.env" "$env_path"

# --check must catch manifest-level errors even without a running Docker daemon.
# A stub records if the setup reaches Docker at all; no host ports are probed.
mkdir "$work/bin"
cat > "$work/bin/docker" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$BM_TEST_DOCKER_LOG"
exit 0
STUB
chmod +x "$work/bin/docker"
export PATH="$work/bin:$PATH"
export BM_TEST_DOCKER_LOG="$work/docker.log"
unset HTTP_PORT HTTPS_PORT

expect_preflight_failure() {
  local error="$1"; shift
  : > "$BM_TEST_DOCKER_LOG"
  if "$@" > "$work/preflight.log" 2>&1; then
    echo "Fehler: ungültige Port- oder Originwerte in vorhandener Konfiguration akzeptiert." >&2; exit 1
  fi
  grep -Fq "$error" "$work/preflight.log"
  [[ ! -s "$BM_TEST_DOCKER_LOG" ]]
}
for stack in internal external; do
  sed "s/^HTTP_PORT=.*/HTTP_PORT='00443'/" "$work/$stack.env" > "$work/edited.env"
  cp "$work/edited.env" "$work/expected.env"
  expect_preflight_failure "HTTP_PORT und HTTPS_PORT" \
    bash setup.sh --stack "$stack" --env-file "$work/edited.env" --check
  cmp "$work/expected.env" "$work/edited.env"
done
for key in HTTP_PORT HTTPS_PORT; do
  for invalid in 0 65536 'x-invalid-port-marker' '8080-8090'; do
    sed "s/^$key=.*/$key='$invalid'/" "$work/internal.env" > "$work/edited.env"
    expect_preflight_failure "Ungültiger Hostport: $key" \
      bash setup.sh --stack internal --env-file "$work/edited.env" --check
    ! grep -Fq 'x-invalid-port-marker' "$work/preflight.log"
  done
done
expect_preflight_failure "Shell-Umgebung" env HTTP_PORT=8444 \
  bash setup.sh --stack internal --env-file "$work/custom.env" --check
expect_preflight_failure "Ungültiger Hostport: HTTPS_PORT" env HTTPS_PORT=65536 \
  bash setup.sh --stack external --env-file "$work/external.env" --check
# A real invocation must stop before engine checks, builds or migrations.
expect_preflight_failure "Shell-Umgebung" env HTTP_PORT=443 \
  bash setup.sh --stack external --env-file "$work/external.env"
# Empty settings keep Compose's default values; valid effective overrides need no daemon.
sed '/^HTTP_PORT=/d; s/^HTTPS_PORT=.*/HTTPS_PORT="" # Standardport/' "$work/internal.env" > "$work/edited.env"
bash setup.sh --stack internal --env-file "$work/edited.env" --check > "$work/valid.log" 2>&1
env HTTP_PORT=8444 HTTPS_PORT=8445 bash setup.sh --stack external --env-file "$work/external.env" --check > "$work/overrides.log" 2>&1
grep -Fq "Compose-Konfiguration gültig" "$work/overrides.log"
sed "s/^HTTP_PORT=.*/HTTP_PORT=8080 # Kommentar/; s/^HTTPS_PORT=.*/HTTPS_PORT='8444' # Kommentar/" "$work/internal.env" > "$work/commented.env"
bash setup.sh --stack internal --env-file "$work/commented.env" --check > "$work/comments.log" 2>&1
sed "s/^HTTPS_PORT=.*/HTTPS_PORT='8444 # kein Kommentar im Wert'/" "$work/internal.env" > "$work/edited.env"
expect_preflight_failure "Ungültiger Hostport: HTTPS_PORT" \
  bash setup.sh --stack internal --env-file "$work/edited.env" --check
echo 'Setup-Port-Preflight: bestehende Dateien und wirksame Shell-Overrides geprüft, kein Docker vor einem Portfehler.'

# A generated valid env can later be edited manually. Treat origin ports just
# like the wizard does, not as arbitrary parseable URL integers.
for key in APPLICATION_URL CSRF_TRUSTED_ORIGINS; do
  for port in 0 65536; do
    sed "s@^$key=.*@$key='https://ris.intern.invalid:$port'@" "$work/internal.env" > "$work/edited.env"
    expect_preflight_failure "Ungültiger Port: $key" \
      bash setup.sh --stack internal --env-file "$work/edited.env" --check
  done
  sed "s@^$key=.*@$key='https://[vertraulicher-origin-marker'@" "$work/internal.env" > "$work/edited.env"
  expect_preflight_failure "Unsicherer HTTPS-Origin: $key" \
    bash setup.sh --stack internal --env-file "$work/edited.env" --check
  ! grep -Eq 'Traceback|vertraulicher-origin-marker' "$work/preflight.log"
done
cp "$work/custom.env" "$work/valid_origin.env"
bash setup.sh --stack internal --env-file "$work/valid_origin.env" --check > "$work/origin.log" 2>&1
grep -Fq 'Compose-Konfiguration gültig' "$work/origin.log"
cmp "$work/custom.env" "$work/valid_origin.env"
for edge in 1 65535; do
  sed "s@^APPLICATION_URL=.*@APPLICATION_URL='https://ris.intern.invalid:$edge'@" "$work/internal.env" > "$work/valid_origin.env"
  bash setup.sh --stack internal --env-file "$work/valid_origin.env" --check > "$work/origin.log" 2>&1
  grep -Fq 'Compose-Konfiguration gültig' "$work/origin.log"
done
echo 'Setup-Origin-Preflight: [1, 65535] akzeptiert, fehlerhafte Origin-Werte werden nicht ausgegeben.'
