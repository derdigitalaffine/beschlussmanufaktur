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
