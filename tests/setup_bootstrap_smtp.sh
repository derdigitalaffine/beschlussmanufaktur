#!/usr/bin/env bash
# Configuration only: isolated .env fixtures and a stub Docker CLI; no mail is sent.
set -Eeuo pipefail
cd "$(dirname "$0")/.."
umask 077
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
unset SMTP_PORT SMTP_SSL SMTP_STARTTLS HTTP_PORT HTTPS_PORT
mkdir "$work/bin"
cat > "$work/bin/docker" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$BM_TEST_DOCKER_LOG"
exit 0
STUB
chmod +x "$work/bin/docker"
export PATH="$work/bin:$PATH"
export BM_TEST_DOCKER_LOG="$work/docker.log"

printf '\n\n\nn\n\n' |
  bash setup.sh --stack external --env-file "$work/prepared.env" --config-only > "$work/setup.log" 2>&1

bad_check() {
  local error="$1"; shift
  : > "$BM_TEST_DOCKER_LOG"
  cp "$work/edited.env" "$work/snapshot.env"
  if "$@" > "$work/rejected.log" 2>&1; then
    echo 'Fehler: ungültige SMTP-Einstellung wurde akzeptiert.' >&2; exit 1
  fi
  grep -Fq "$error" "$work/rejected.log"
  [[ ! -s "$BM_TEST_DOCKER_LOG" ]]
  cmp "$work/edited.env" "$work/snapshot.env"
}

cp "$work/prepared.env" "$work/edited.env"
printf "SMTP_SSL='TRUE'\n" >> "$work/edited.env"
bad_check 'SMTP STARTTLS und SSL dürfen nicht beide aktiv sein' \
  bash setup.sh --stack external --env-file "$work/edited.env" --check
cp "$work/prepared.env" "$work/edited.env"
bad_check 'Shell-Umgebung' env SMTP_SSL=true \
  bash setup.sh --stack external --env-file "$work/edited.env"
for value in 0 65536 'ungültiger-testwert'; do
  cp "$work/prepared.env" "$work/edited.env"
  printf "SMTP_PORT='%s'\n" "$value" >>"$work/edited.env"
  bad_check 'Ungültiger SMTP-Port' \
    bash setup.sh --stack external --env-file "$work/edited.env" --check
  ! grep -Fq 'ungültiger-testwert' "$work/rejected.log"
done
cp "$work/prepared.env" "$work/edited.env"
printf "SMTP_STARTTLS='tru'\n" >> "$work/edited.env"
bad_check 'SMTP_STARTTLS: true oder false' \
  bash setup.sh --stack external --env-file "$work/edited.env" --check

cp "$work/prepared.env" "$work/edited.env"
printf "SMTP_PORT='465' # explizit\nSMTP_STARTTLS=FaLsE\nSMTP_SSL=TRUE\n" >> "$work/edited.env"
bash setup.sh --stack external --env-file "$work/edited.env" --check > "$work/valid.log" 2>&1
grep -Fq 'Compose-Konfiguration gültig' "$work/valid.log"
bad_check 'Shell-Umgebung' env SMTP_PORT=65536 \
  bash setup.sh --stack external --env-file "$work/edited.env" --check

for mode in starttls ssl; do
  port=0587; [[ "$mode" != ssl ]] || port=0465
  printf '\n\nmail.example.invalid\n%s\n%s\n\nfixture-password-nicht-loggen\nabsender@example.invalid\nn\n\n' "$mode" "$port" |
    bash setup.sh --stack external --env-file "$work/$mode.env" --config-only > "$work/$mode.log" 2>&1
  grep -Fxq "SMTP_PORT='${port#0}'" "$work/$mode.env"
  ! grep -Fq 'fixture-password-nicht-loggen' "$work/$mode.log"
done
grep -Fxq "SMTP_STARTTLS='true'" "$work/starttls.env"
grep -Fxq "SMTP_SSL='true'" "$work/ssl.env"
echo 'SMTP-Preflight: Dezimalport, Defaults und Konflikte vor Docker geprüft; kein Mailversand.'
