#!/usr/bin/env bash
# Isolated CLI regression. No Docker, real configuration, network or installation.
set -Eeuo pipefail
umask 077
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
mkdir "$work/bin"
cat > "$work/bin/docker" <<'STUB'
#!/usr/bin/env bash
# Never reach Docker in these argument/config-only probes, even on a CI host.
printf 'unexpected Docker invocation\n' >> "$BM_ARGUMENT_DOCKER_LOG"
exit 92
STUB
chmod 700 "$work/bin/docker"
export PATH="$work/bin:$PATH"
export BM_ARGUMENT_DOCKER_LOG="$work/docker.log"
: > "$BM_ARGUMENT_DOCKER_LOG"

answers() {
  if [[ "$1" == internal ]]; then
    printf '\n\n\nn\nn\n\n'
  else
    printf '\n\n\nn\n\n'
  fi
}

reject() {
  local stack="$1" label="$2"
  shift 2
  local cwd="$work/$stack-$label" log="$work/$stack-$label.log"
  mkdir "$cwd"
  if (cd "$cwd"; answers "$stack" |
    bash "$root/setup.sh" --stack "$stack" --config-only --env-file "$@") > "$log" 2>&1; then
    printf 'Fehler: %s akzeptiert ungültige Pfadeingabe (%s).\n' "$stack" "$label" >&2
    exit 1
  fi
  grep -Fq -- '--env-file benötigt einen Pfad' "$log"
  [[ -z "$(find "$cwd" -mindepth 1 -print -quit)" ]] || {
    printf 'Fehler: %s hat vor der Pfadablehnung eine Datei erzeugt (%s).\n' "$stack" "$label" >&2
    exit 1
  }
  [[ ! -s "$BM_ARGUMENT_DOCKER_LOG" ]]
}

accept() {
  local stack="$1" label="$2"
  local cwd="$work/$stack-$label" log="$work/$stack-$label.log" arg target
  mkdir "$cwd"
  case "$label" in
    ordinary) arg='private config.env'; target="$cwd/$arg" ;;
    explicit-relative) arg='./--check'; target="$cwd/--check" ;;
    explicit-absolute) arg="$cwd/-config"; target="$arg" ;;
    *) exit 1 ;;
  esac
  (cd "$cwd"; answers "$stack" |
    bash "$root/setup.sh" --stack "$stack" --config-only --env-file "$arg") > "$log" 2>&1
  [[ -f "$target" && ! -L "$target" ]]
  [[ "$(stat -c '%a' -- "$target")" == 600 ]]
  grep -Fxq -- "BM_SETUP_STACK='$stack'" "$target"
  [[ ! -s "$BM_ARGUMENT_DOCKER_LOG" ]]
}

for stack in internal external; do
  reject "$stack" missing
  reject "$stack" empty ''
  reject "$stack" check --check
  reject "$stack" help --help
  reject "$stack" next-stack --stack
  reject "$stack" short-help -h
  reject "$stack" config-only --config-only
  reject "$stack" unqualified -private
  accept "$stack" ordinary
  accept "$stack" explicit-relative
  accept "$stack" explicit-absolute
done

printf 'Setup-Pfadargumente: 16 Ablehnungen und 6 private Konfigurationen, ohne Docker-Aufruf.\n'
