#!/usr/bin/env bash
# Real Split-Installer CLI; every Docker/DNS command is a local stub.
# The generated synthetic env is never printed.
set -Eeuo pipefail
export LC_ALL=C.UTF-8
umask 077
cd "$(dirname -- "$0")/.."
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
mkdir "$work/bin"
export BM_SCALAR_TRACE="$work/docker.trace" BM_SCALAR_DNS="$work/dns.trace"
cat > "$work/bin/docker" <<'STUB'
#!/usr/bin/env bash
set -eu
printf '%s\n' "$*" >> "$BM_SCALAR_TRACE"
case "$*" in
  'compose version'|'info'|*' config --quiet'|*' ps --all --services'|\
  'ps -aq --filter label=com.docker.compose.project=beschlussmanufaktur'|\
  'ps -aq --filter label=com.docker.compose.project=beschlussmanufaktur-external') exit 0 ;;
  *) exit 98 ;;
esac
STUB
cat > "$work/bin/getent" <<'STUB'
#!/usr/bin/env bash
# Correctly normalized localhost values do not require even this stub.
printf '%s\n' 'unexpected DNS diagnostic' >> "$BM_SCALAR_DNS"
exit 2
STUB
chmod 700 "$work/bin/docker" "$work/bin/getent"
export PATH="$work/bin:$PATH"

fail() { printf 'Scalar bootstrap test (%s/%s): %s\n' "$profile" "$variant" "$*" >&2; exit 1; }

valid=0
invalid=0
for profile in internal external; do
  variant=create
  export config="$work/$profile scalar.env"
  if [[ "$profile" == internal ]]; then
    printf '\n\n\nn\nn\n\n' | env -u SMTP_HOST -u SMTP_FROM bash setup.sh --stack internal --env-file "$config" --config-only > "$work/create.log" 2>&1
  else
    printf '\n\n\nn\n\n' | env -u SMTP_HOST -u SMTP_FROM bash setup.sh --stack external --env-file "$config" --config-only > "$work/create.log" 2>&1
  fi
  cp "$config" "$work/base"
  for variant in mixed-quotes unquoted-spaces empty-host missing-host empty-from missing-from shell-empty-host shell-empty-from; do
    # Retain all other generated synthetic fields byte-for-byte; only the
    # ordinary scalar fields below get alternate accepted spellings.
    awk '!/^(SMTP_HOST|SMTP_FROM|SITE_ADDRESS|PROTECTED_HOST|PUBLIC_HOST)=/' "$work/base" > "$config"
    if [[ "$profile" == internal ]]; then
      printf '%s\n' '  SITE_ADDRESS = "localhost"  ' >> "$config"
    else
      printf '%s\n' '  PROTECTED_HOST = "gremien.localhost"  ' "  PUBLIC_HOST = 'info.localhost'  " >> "$config"
    fi
    host_line='  SMTP_HOST = "smtp.example.invalid"  '
    from_line="  SMTP_FROM = 'setup@example.invalid'  "
    overrides=()
    expected_message='Deployment nicht gestartet.'
    case "$variant" in
      mixed-quotes) ;;
      unquoted-spaces) host_line='  SMTP_HOST = smtp.example.invalid  '; from_line='  SMTP_FROM = setup@example.invalid  ' ;;
      empty-host) host_line='  SMTP_HOST = ""  '; expected_message='Vor echtem Deploy SMTP_HOST setzen (.env)' ;;
      missing-host) host_line=''; expected_message='Vor echtem Deploy SMTP_HOST setzen (.env)' ;;
      empty-from) from_line="  SMTP_FROM = ''  "; expected_message='Vor echtem Deploy SMTP_FROM setzen (.env)' ;;
      missing-from) from_line=''; expected_message='Vor echtem Deploy SMTP_FROM setzen (.env)' ;;
      shell-empty-host) overrides=('SMTP_HOST='); expected_message='Vor echtem Deploy SMTP_HOST setzen (Shell-Umgebung)' ;;
      shell-empty-from) overrides=('SMTP_FROM='); expected_message='Vor echtem Deploy SMTP_FROM setzen (Shell-Umgebung)' ;;
    esac
    if [[ -n "$host_line" ]]; then printf '%s\n' "$host_line" >> "$config"; fi
    if [[ -n "$from_line" ]]; then printf '%s\n' "$from_line" >> "$config"; fi
    chmod 600 "$config"
    cp "$config" "$work/unchanged"
    : > "$BM_SCALAR_TRACE"
    : > "$BM_SCALAR_DNS"
    # Configuration-only checks remain valid, even when SMTP deployment is
    # not yet configured. The actual deployment preflight remains stricter.
    env -u SMTP_HOST -u SMTP_FROM bash setup.sh --stack "$profile" --env-file "$config" --check > "$work/check.log" 2>&1 || fail 'accepted private config did not pass check'
    cmp -s "$config" "$work/unchanged" || fail 'check modified config'
    : > "$BM_SCALAR_TRACE"
    rc=0
    if [[ "$profile" == internal ]]; then
      printf 'j\nn\n' | env -u SMTP_HOST -u SMTP_FROM "${overrides[@]}" script -qec 'bash setup.sh --stack internal --env-file "$config"' /dev/null > "$work/preflight.log" 2>&1 || rc=$?
    else
      printf 'j\nn\n' | env -u SMTP_HOST -u SMTP_FROM "${overrides[@]}" bash setup.sh --stack external --env-file "$config" > "$work/preflight.log" 2>&1 || rc=$?
    fi
    [[ "$rc" == 1 ]] || fail "expected safe exit 1, got $rc"
    grep -Fq "$expected_message" "$work/preflight.log" || fail 'missing expected preflight message'
    cmp -s "$config" "$work/unchanged" || fail 'preflight modified config'
    [[ ! -s "$BM_SCALAR_DNS" ]] || fail 'wrong hostname sent to DNS diagnostic'
    case "$variant" in
      mixed-quotes|unquoted-spaces)
        [[ "$(wc -l < "$BM_SCALAR_TRACE")" == 5 ]] || fail 'did not reach exactly the read-only preflight steps'
        grep -Fq 'Erstinstallation ausführen?' "$work/preflight.log" || fail 'missing explicit confirmation'
        valid=$((valid+1))
        ;;
      *)
        [[ ! -s "$BM_SCALAR_TRACE" ]] || fail 'missing SMTP value reached Docker'
        invalid=$((invalid+1))
        ;;
    esac
  done
done
printf 'Scalar bootstrap: %s accepted configurations reached only explicit read-only confirmation; %s missing/empty/override cases rejected before Docker; bytes unchanged, no actual install/DNS/SMTP.\n' "$valid" "$invalid"
