#!/usr/bin/env bash
# Geführte Erstinstallation. Kein Upgrade-, Restore- oder Produktionsfreigabewerkzeug.
set -Eeuo pipefail
umask 077

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
STACK=""
ENV_FILE="$ROOT/.env"
CONFIG_ONLY=0
CHECK_ONLY=0
INITIAL_USER_ONLY=0
CURRENT_STEP="Start"
SHOW_STATUS_ON_ABORT=0
TMP_ENV=""
BACKUP_TARGET=""
BACKUP_KEY_FILE=""
COMPOSE_FILE=""

say() { printf '\n%s\n' "$*" >&2; }
warn() { printf 'HINWEIS: %s\n' "$*" >&2; }
die() { printf 'FEHLER [%s]: %s\n' "$CURRENT_STEP" "$*" >&2; exit 1; }
print_config_check_hint() {
  say "Nächster Schritt aus dem Repository: dieselbe Datei prüfen (startet keine Container)."
  printf '  bash setup.sh --stack %q --check --env-file %q\n' "$STACK" "$ENV_FILE" >&2
}
cleanup() {
  local status=$?
  if [[ -n "$TMP_ENV" && -e "$TMP_ENV" ]]; then rm -f -- "$TMP_ENV"; fi
  if (( status != 0 )); then
    if (( SHOW_STATUS_ON_ABORT )); then
      warn "Abbruch ohne Löschen von Datenvolumes. Zuerst Status desselben Stacks prüfen (nur lesend):"
      printf '  docker compose --env-file %q -f %q ps --all\n' "$ENV_FILE" "$COMPOSE_FILE" >&2
      warn "Bei vorhandenen Anwendungskontainern nicht erneut als Erstinstallation starten; siehe docs/12-installation.md."
    else
      warn "Abbruch ohne Löschen von Datenvolumes. Ursache beheben und Setup erneut ausführen."
    fi
  fi
}
trap cleanup EXIT

usage() {
  cat <<'HELP'
Beschlussmanufaktur – geführtes Erstinstallations-Setup

  bash setup.sh --stack internal
  bash setup.sh --stack external
  bash setup.sh --stack internal --config-only
  bash setup.sh --stack external --check
  bash setup.sh --stack internal --initial-user-only

Optionen:
  --stack internal|external   interner bzw. getrennter externer Host
  --env-file DATEI           private Compose-Umgebungsdatei (Standard: .env)
  --config-only              nur .env anlegen und prüfen; kein Docker benötigt
  --check                    bestehende .env prüfen, keine Änderungen
  --initial-user-only        erstes Verwaltungskonto nachholen (nur internal,
                             vorhandene DB/Migration, interaktives Terminal)
  --help                     diese Hilfe

WICHTIG: Extern und intern auf ZWEI getrennten Hosts ausführen.
  internal = nur internes Fachsystem. external = geschütztes und öffentliches Portal.
  Ein vollständiges Einzelserver-Profil (single) ist noch nicht verfügbar (#109/#110).
Kein automatisches Update, keine Root-CA-Installation, kein Firewall-Setup
und keine Freigabe zum produktiven Einsatz. Niemals 'docker compose down -v'.
HELP
}

while (( $# > 0 )); do
  case "$1" in
    --stack) (( $# >= 2 )) || die "--stack erwartet internal oder external"; STACK="$2"; shift 2 ;;
    --env-file) (( $# >= 2 )) || die "--env-file benötigt einen Pfad"; ENV_FILE="$2"; shift 2 ;;
    --config-only) CONFIG_ONLY=1; shift ;;
    --check) CHECK_ONLY=1; shift ;;
    --initial-user-only) INITIAL_USER_ONLY=1; shift ;;
    --help|-h) usage; exit 0 ;;
    *) die "Unbekannte Option: $1 (siehe --help)" ;;
  esac
done
(( ! (CONFIG_ONLY && CHECK_ONLY) )) || die "--config-only und --check schließen sich aus."
(( ! (INITIAL_USER_ONLY && (CONFIG_ONLY || CHECK_ONLY)) )) || die "--initial-user-only ist nicht mit --check oder --config-only kombinierbar."
[[ -n "$STACK" ]] || die "Bitte --stack internal oder --stack external angeben."
case "$STACK" in
  internal|external) ;;
  single) die "Das vollständige Einzelserver-Profil (--stack single) ist noch nicht verfügbar. --stack internal installiert nur das Fachsystem. Die beiden vorhandenen Stacks nicht auf demselben Host starten. Stand: docs/12-installation.md und #109/#110." ;;
  *) die "Ungültiger Stack. Unterstützt: internal oder external (siehe --help)." ;;
esac
(( ! INITIAL_USER_ONLY )) || [[ "$STACK" == internal ]] || die "Ein erstes Verwaltungskonto darf nur im internen Fachsystem erstellt werden."
[[ "$ENV_FILE" = /* ]] || ENV_FILE="$PWD/$ENV_FILE"
# Innerhalb des Repositorys nur Namen verwenden, die .gitignore verlässlich abdeckt.
# So wird auch eine mit --env-file erstellte Konfiguration nicht versehentlich committed.
if [[ "$ENV_FILE" == "$ROOT/"* ]]; then
  case "${ENV_FILE##*/}" in
    .env|.env.*) ;;
    *) die "Konfigurationsdateien im Repository müssen .env oder .env.* heißen (Git-Ignore-Schutz)." ;;
  esac
fi
COMPOSE_FILE="$ROOT/compose.yaml"
[[ "$STACK" == external ]] && COMPOSE_FILE="$ROOT/compose.external.yaml"

command -v python3 >/dev/null 2>&1 || die "Python 3 fehlt (wird zum Erzeugen sicherer Schlüssel benötigt)."
[[ -f "$COMPOSE_FILE" ]] || die "Compose-Datei fehlt: $COMPOSE_FILE"

prompt() {
  local __name="$1" label="$2" default="$3" answer=""
  if [[ -n "$default" ]]; then
    printf '%s [%s]: ' "$label" "$default" >&2
  else
    printf '%s: ' "$label" >&2
  fi
  IFS= read -r answer || die "Eingabe abgebrochen."
  printf -v "$__name" '%s' "${answer:-$default}"
}
secret_prompt() {
  local __name="$1" label="$2" answer=""
  printf '%s (verdeckt): ' "$label" >&2
  IFS= read -rs answer || die "Eingabe abgebrochen."
  printf '\n' >&2
  printf -v "$__name" '%s' "$answer"
}
confirm() {
  local reply=""
  prompt reply "$1 [j/N]" "n"
  [[ "$reply" == j || "$reply" == J || "$reply" == ja || "$reply" == JA ]]
}
random_token() {
  python3 -c 'import secrets; print(secrets.token_urlsafe(64))'
}
fernet_token() {
  python3 -c 'import base64,os; print(base64.urlsafe_b64encode(os.urandom(32)).decode("ascii"))'
}
new_uuid() {
  python3 -c 'import uuid; print(uuid.uuid4())'
}
valid_hostname() {
  python3 - "$1" <<'PY'
import re,sys
host=sys.argv[1]
labels=host.split(".")
if not host or len(host)>253 or any(
    len(label)>63 or not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?", label)
    for label in labels
):
    sys.exit(1)
PY
}
valid_origin() {
  python3 - "$1" <<'PY'
import sys
from urllib.parse import urlsplit
try:
    u = urlsplit(sys.argv[1])
    assert u.scheme == "https" and u.hostname and not u.username and not u.password
    assert not u.path and not u.query and not u.fragment
    import re
    assert len(u.hostname) <= 253 and all(
        re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?", label)
        for label in u.hostname.split(".")
    )
    assert u.port is None or 1 <= u.port <= 65535
except (AssertionError, ValueError):
    sys.exit(1)
PY
}
same_dns_name() {
  local LC_ALL=C
  [[ "${1,,}" == "${2,,}" ]]
}
require_hostname() {
  valid_hostname "$2" || die "$1: nur ein Hostname ohne Protokoll/Port/Pfad, keine Wildcards."
}
require_origin() {
  valid_origin "$2" || die "$1: vollständiger HTTPS-Origin ohne Pfad erforderlich."
}
# Kompatibel mit Compose-dotenv: einfache Quotes verhindern '$'-Interpolation.
# Keine Zugangsdaten in Prozessargumenten, Debug-Traces oder auf stdout.
write_env() {
  local key="$1" value="$2"
  [[ "$value" != *$'\n'* && "$value" != *$'\r'* ]] || die "Mehrzeilige Werte für $key sind nicht zulässig."
  value="${value//\'/\\\'}"
  printf "%s='%s'\n" "$key" "$value" >> "$TMP_ENV"
}
require_private_env() {
  local private_file="${1:-$ENV_FILE}"
  [[ -f "$private_file" && ! -L "$private_file" ]] || die "Konfigurationsdatei fehlt oder ist ein Symlink: $private_file"
  python3 - "$private_file" "$STACK" "$CONFIG_ONLY" <<'PY'
import base64,os,re,stat,sys,uuid
from pathlib import Path
from urllib.parse import urlsplit
p=Path(sys.argv[1])
mode=stat.S_IMODE(p.stat().st_mode)
if mode & 0o077:
    sys.exit("FEHLER: .env muss ausschließlich für den Eigentümer lesbar sein (chmod 600).")
values={}
network_values={}
network_defaults={"HTTP_PORT":"80","HTTPS_PORT":"443","SMTP_PORT":"587",
                  "SMTP_STARTTLS":"true","SMTP_SSL":"false"}
for line in p.read_text(encoding="utf-8").splitlines():
    line=line.strip()
    if not line or line.startswith("#"):
        continue
    if "=" not in line:
        sys.exit("FEHLER: Ungültige Zeile in .env.")
    key,val=line.split("=",1)
    key=key.strip()
    if not re.fullmatch(r"[A-Z][A-Z0-9_]*",key):
        sys.exit("FEHLER: Ungültiger Variablenname in .env.")
    if key in network_defaults:
        # Keep quotes until we can distinguish an inline comment from a literal.
        network_values[key]=val
    val=val.strip()
    if val.startswith("'") and val.endswith("'"):
        val=val[1:-1].replace("\\'","'")
    elif val.startswith('"') and val.endswith('"'):
        val=val[1:-1]
    if key in values:
        sys.exit("FEHLER: Doppelte Konfigurationsvariable: "+key)
    values[key]=val
stack=sys.argv[2]
if values.get("BM_SETUP_STACK") not in ("",stack):
    sys.exit("FEHLER: .env gehört zu einem anderen Stack. Getrennte Hosts/Konfigurationsdateien nutzen.")
def required(key,n=1):
    if len(values.get(key,"")) < n:
        sys.exit("FEHLER: Wert fehlt oder ist zu kurz: "+key)
def valid_host(v):
    return bool(v and len(v)<=253 and all(
        len(label)<=63 and re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?",label)
        for label in v.split(".")
    ))
def host(key):
    required(key)
    if not valid_host(values[key]):
        sys.exit("FEHLER: Ungültiger Hostname: "+key)
def origin(key):
    required(key)
    try:
        u=urlsplit(values[key])
    except ValueError:
        sys.exit("FEHLER: Unsicherer HTTPS-Origin: "+key)
    if u.scheme!="https" or not valid_host(u.hostname) or u.username or u.password or u.path or u.query or u.fragment:
        sys.exit("FEHLER: Unsicherer HTTPS-Origin: "+key)
    try:
        port=u.port
    except ValueError:
        sys.exit("FEHLER: Ungültiger Port: "+key)
    if port is not None and not 1<=port<=65535:
        sys.exit("FEHLER: Ungültiger Port: "+key)
def invalid_network_value(key,source):
    if key in ("SMTP_STARTTLS","SMTP_SSL"):
        sys.exit("FEHLER: "+key+": true oder false erwartet ("+source+").")
    label="SMTP-Port" if key=="SMTP_PORT" else "Hostport"
    sys.exit("FEHLER: Ungültiger "+label+": "+key+" ("+source+"). Erlaubt: 1–65535.")
def check_network_settings(config,source):
    effective={key:config.get(key) or default for key,default in network_defaults.items()}
    for key in ("HTTP_PORT","HTTPS_PORT","SMTP_PORT"):
        value=effective[key]
        if not re.fullmatch(r"[0-9]{1,5}",value) or not 1<=int(value)<=65535:
            invalid_network_value(key,source)
    if int(effective["HTTP_PORT"])==int(effective["HTTPS_PORT"]):
        sys.exit("FEHLER: HTTP_PORT und HTTPS_PORT müssen verschieden sein ("+source+").")
    for key in ("SMTP_STARTTLS","SMTP_SSL"):
        effective[key]=effective[key].lower()
        if effective[key] not in ("true","false"):
            invalid_network_value(key,source)
    if effective["SMTP_STARTTLS"]==effective["SMTP_SSL"]=="true":
        sys.exit("FEHLER: SMTP STARTTLS und SSL dürfen nicht beide aktiv sein ("+source+").")
# Ordinary dotenv quotes and inline comments are allowed for these scalar settings.
file_settings={}
for key,raw in network_values.items():
    match=re.fullmatch(r"""[ \t]*(?:'([A-Za-z0-9]{0,5})'|"([A-Za-z0-9]{0,5})"|([A-Za-z0-9]{0,5}))(?:[ \t]+#.*)?[ \t]*""",raw)
    if not match:
        invalid_network_value(key,".env")
    file_settings[key]=next(value for value in match.groups() if value is not None)
check_network_settings(file_settings,".env")
if sys.argv[3]!="1":
    # Explicit shell variables win over --env-file; empty values use Compose's :- defaults.
    overrides={key:os.environ[key] for key in network_defaults if key in os.environ}
    if overrides:
        check_network_settings({**file_settings,**overrides},"Shell-Umgebung")
def fernet(key):
    required(key)
    try: valid=base64.urlsafe_b64decode(values[key].encode())
    except Exception: valid=b""
    if len(valid)!=32: sys.exit("FEHLER: Ungültiger 256-Bit-Schlüssel: "+key)
if stack=="internal":
    for key in ("DJANGO_SECRET_KEY",): required(key,50)
    required("POSTGRES_PASSWORD",32)
    fernet("DATA_ENCRYPTION_KEY")
    host("SITE_ADDRESS")
    origin("APPLICATION_URL")
    origin("CSRF_TRUSTED_ORIGINS")
    required("TLS_INTERNAL_AGENT_KEY",32)
else:
    for key in ("PROTECTED_SECRET_KEY","PUBLIC_SECRET_KEY"): required(key,50)
    if values["PROTECTED_SECRET_KEY"]==values["PUBLIC_SECRET_KEY"]:
        sys.exit("FEHLER: Verschiedene interne Schlüssel für protected/public erforderlich.")
    for key in ("PROTECTED_DB_PASSWORD","PUBLIC_DB_PASSWORD"): required(key,32)
    if values["PROTECTED_DB_PASSWORD"]==values["PUBLIC_DB_PASSWORD"]:
        sys.exit("FEHLER: Die beiden Datenbanken brauchen verschiedene Passwörter.")
    fernet("PROTECTED_DATA_ENCRYPTION_KEY")
    host_keys=("PROTECTED_HOST","PUBLIC_HOST")
    host_defaults=dict(zip(host_keys,("gremien.localhost","info.localhost")))
    def check_external_hosts(config,source):
        names=[]
        for key in host_keys:
            value=config[key]
            if not valid_host(value):
                sys.exit("FEHLER: Ungültiger Hostname: "+key+" ("+source+").")
            names.append(value.lower())  # DNS names are case-insensitive.
        if names[0]==names[1]:
            sys.exit("FEHLER: Geschütztes und öffentliches Portal brauchen verschiedene Hosts ("+source+").")
    for key in host_keys:
        required(key)
    file_hosts={key:values[key] for key in host_keys}
    check_external_hosts(file_hosts,".env")
    if sys.argv[3]!="1" and any(key in os.environ for key in host_keys):
        # Same precedence and empty-value defaults as compose.external.yaml.
        effective={key:os.environ.get(key,file_hosts[key]) or host_defaults[key] for key in host_keys}
        check_external_hosts(effective,"Shell-Umgebung")
    required("TLS_EXTERNAL_AGENT_KEY",32)
if values.get("EXCHANGE_SOURCE"):
    try: uuid.UUID(values["EXCHANGE_SOURCE"])
    except ValueError: sys.exit("FEHLER: EXCHANGE_SOURCE muss eine UUID sein.")
    if stack=="internal":
        for key in ("EXCHANGE_PROTECTED_KEY","EXCHANGE_PUBLIC_KEY"):required(key,32)
        for key in ("EXCHANGE_PROTECTED_URL","EXCHANGE_PUBLIC_URL"):origin(key)
    else:
        for key in ("EXCHANGE_PROTECTED_KEY","EXCHANGE_PUBLIC_KEY"):required(key,32)
else:
    for key in ("EXCHANGE_PROTECTED_KEY","EXCHANGE_PUBLIC_KEY","EXCHANGE_PROTECTED_URL","EXCHANGE_PUBLIC_URL"):
        if values.get(key):
            sys.exit("FEHLER: Exchange-Konfiguration unvollständig: EXCHANGE_SOURCE fehlt.")
print("Konfiguration geprüft; Schlüssel und Passwörter wurden nicht ausgegeben.")
PY
}
read_value() {
  python3 - "$ENV_FILE" "$1" <<'PY'
import sys
from pathlib import Path
for raw in Path(sys.argv[1]).read_text().splitlines():
    if raw.startswith(sys.argv[2]+"="):
        value=raw.split("=",1)[1]
        if len(value)>=2 and value[0]==value[-1]=="'":
            value=value[1:-1].replace("\\'","'")
        print(value)
        break
PY
}
compose() {
  docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" "$@"
}
check_compose() {
  command -v docker >/dev/null 2>&1 || die "Docker CLI fehlt; Anleitung: https://docs.docker.com/engine/install/"
  docker compose version >/dev/null 2>&1 || die "Docker Compose v2 fehlt."
  docker info >/dev/null 2>&1 || die "Docker Engine nicht erreichbar oder Benutzer hat keinen Zugriff."
  compose config --quiet || die "Docker Compose-Konfiguration ungültig."
}
dns_hint() {
  local hostname="$1"
  [[ "$hostname" != localhost && "$hostname" != *.localhost ]] || return 0
  if command -v getent >/dev/null 2>&1; then
    if getent ahosts "$hostname" >/dev/null 2>&1; then
      say "DNS: $hostname ist auf diesem Host auflösbar. Zieladresse und Split-DNS zusätzlich prüfen."
    else
      warn "$hostname ist auf diesem Host nicht auflösbar; DNS vor Nutzung korrekt setzen."
    fi
  fi
}
check_existing_services() {
  local existing="" other_project="" other_containers=""
  # Separate Hostgrenze: nie beide Compose-Projekte auf demselben Docker-Host.
  other_project=beschlussmanufaktur-external
  [[ "$STACK" == external ]] && other_project=beschlussmanufaktur
  if ! other_containers="$(docker ps -aq --filter "label=com.docker.compose.project=$other_project" 2>/dev/null)"; then
    die "Die andere Betriebszone konnte nicht geprüft werden. Docker-Kontext und Zugriff auf die Containerliste prüfen. Installation nicht gestartet."
  fi
  if [[ -n "$other_containers" ]]; then
    die "Andere Betriebszone auf demselben Docker-Host erkannt ($other_project). Intern/extern getrennt betreiben."
  fi
  # Auch gestoppte Anwendungskontainer zeigen eine bereits betriebene Installation an.
  if ! existing="$(compose ps --all --services 2>/dev/null)"; then
    die "Bestehende Dienste konnten nicht geprüft werden. Docker-Kontext und Zugriff auf die Compose-Dienstliste prüfen. Installation nicht gestartet."
  fi
  while IFS= read -r svc; do
    [[ -n "$svc" ]] || continue
    case "$svc" in
      db|protected-db|public-db) ;;
      *) die "Bereits vorhandener Dienst erkannt ($svc). Dieses Skript ist NUR für Erstinstallationen; Updates nach docs/12-installation.md." ;;
    esac
  done <<< "$existing"
}
backup_key() {
  local file="$1"
  [[ "$file" == /* ]] || die "Schlüsselpfad muss absolut sein."
  [[ "$file" != "$ROOT/"* ]] || die "Backup-Schlüssel außerhalb des Repositorys speichern."
  if [[ -e "$file" || -L "$file" ]]; then
    python3 - "$file" <<'PY'
import os,stat,sys
p=sys.argv[1]
if not os.path.isfile(p) or stat.S_IMODE(os.stat(p).st_mode)&0o077:
    sys.exit("FEHLER: Vorhandener Backup-Schlüssel muss eine reguläre Datei mit 0600 sein.")
PY
    return 0
  fi
  python3 - "$file" <<'PY'
import base64,os,pathlib,sys
p=pathlib.Path(sys.argv[1])
p.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
fd=os.open(p,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
with os.fdopen(fd,"wb") as file:
    file.write(base64.urlsafe_b64encode(os.urandom(32))+b"\n")
PY
  say "Backup-Schlüssel privat erstellt; an einem getrennten sicheren Ort hinterlegen."
}

# Die Ersteinrichtung bleibt in Django: keine Passwortübergabe als CLI-Parameter,
# Docker-Environment, .env-Datei oder Shell-Prozessargument.
require_initial_user_terminal() {
  [[ -t 0 && -t 1 ]] || die "Für die Einrichtung des ersten Kontos ist ein interaktives Terminal erforderlich. Ohne TTY keine Passwortübergabe per Skript/Pipe."
}

bootstrap_initial_user() {
  local status="" line="" result=""
  CURRENT_STEP="Erstbenutzer prüfen"
  if ! status="$(compose run --rm -T --no-deps backend python manage.py shell -c 'from core.models import User; print("BM_INITIAL_USER_EXISTS=" + ("yes" if User.objects.exists() else "no"))')"; then
    die "Benutzerstatus konnte nicht ermittelt werden. Datenbank und Migrationen prüfen; kein weiterer Benutzer wurde angelegt."
  fi
  # Django may emit unrelated informational lines. Only one exact status
  # line is authoritative; duplicates or malformed status lines must fail closed.
  while IFS= read -r line; do
    case "$line" in
      BM_INITIAL_USER_EXISTS=yes|BM_INITIAL_USER_EXISTS=no)
        [[ -z "$result" ]] || die "Unbekannter Benutzerstatus: mehrere Statuszeilen; keine Kontoanlage."
        result="${line#*=}"
        ;;
      BM_INITIAL_USER_EXISTS=*)
        die "Unbekannter Benutzerstatus: ungültige Statuszeile; keine Kontoanlage."
        ;;
    esac
  done <<< "$status"
  case "$result" in
    yes)
      say "Es existieren bereits Konten. Der einmalige Bootstrap wird nicht wiederholt. Weitere Menschen sicher über »Menschen und Rollen« einladen."
      ;;
    no)
      require_initial_user_terminal
      say "Erstes Verwaltungskonto und Verwaltungsverbund einrichten."
      say "Bitte E-Mail-Adresse, Namen des Verwaltungsverbunds und ein sicheres Passwort (mit Bestätigung) eingeben."
      say "Das Passwort wird direkt im Django-Container verdeckt gelesen und nie in .env oder in den Setup-Logs gespeichert."
      CURRENT_STEP="Erstkonto erstellen"
      compose run --rm --no-deps backend python manage.py bootstrap || die "Kontoanlage fehlgeschlagen. Kein Standardbenutzer wurde angelegt; Eingaben prüfen."
      say "Verwaltungskonto eingerichtet. Anmeldung benötigt zusätzlich den E-Mail-Code aus der konfigurierten SMTP-Zustellung."
      ;;
    *) die "Unbekannter Benutzerstatus; aus Sicherheitsgründen keine Kontoanlage." ;;
  esac
}

CURRENT_STEP="Konfiguration"
say "Beschlussmanufaktur – geführte Erstinstallation ($STACK)"
warn "Entwicklungsstand, noch nicht produktiv freigegeben. Caddy nutzt aktuell eine lokale CA (tls internal)."
if [[ "$STACK" == external ]]; then
  warn "Externe und interne Instanz brauchen getrennte Hosts und Datenbanken; nie gemeinsam deployen."
fi

if (( ! CHECK_ONLY )); then
  if (( INITIAL_USER_ONLY )); then
    [[ -f "$ENV_FILE" ]] || die "Für --initial-user-only wird eine bereits eingerichtete .env benötigt. Zuerst die reguläre Erstinstallation durchführen."
    require_private_env
  elif [[ -f "$ENV_FILE" ]]; then
    require_private_env
    if (( CONFIG_ONLY )); then
      say "Vorhandene private Konfiguration unverändert übernommen: $ENV_FILE"
      print_config_check_hint
      exit 0
    fi
    confirm "Vorhandene .env weiterverwenden? Es werden keine Schlüssel überschrieben." || die "Nichts verändert."
  else
    [[ ! -e "$ENV_FILE" && ! -L "$ENV_FILE" ]] || die "Unsichere oder unzugängliche Konfigurationsdatei."
    mkdir -p -- "$(dirname "$ENV_FILE")"
    TMP_ENV="$(mktemp "$(dirname "$ENV_FILE")/.bm-setup.XXXXXX")"
    chmod 600 "$TMP_ENV"
    write_env BM_SETUP_STACK "$STACK"
    write_env HTTP_PORT 80

    if [[ "$STACK" == internal ]]; then
      prompt site "DNS-/Host-Name des internen Fachsystems (ohne Schema)" "localhost"
      require_hostname SITE_ADDRESS "$site"
      prompt port "HTTPS-Port am Host (Browserzugriff)" "443"
      [[ "$port" =~ ^[0-9]{1,5}$ ]] || die "Ungültiger HTTPS-Port."
      # A leading zero is a decimal port spelling, never Bash's octal notation.
      port=$((10#$port))
      (( port>=1 && port<=65535 )) || die "Ungültiger HTTPS-Port."
      (( port!=80 )) || die "HTTPS-Port 80 kollidiert mit dem bereits vorgesehenen HTTP-Port. Bitte einen anderen HTTPS-Port wählen."
      origin="https://$site"
      if [[ "$port" != 443 ]]; then origin="$origin:$port"; fi
      write_env SITE_ADDRESS "$site"
      write_env HTTPS_PORT "$port"
      write_env APPLICATION_URL "$origin"
      write_env DJANGO_ALLOWED_HOSTS "$site,localhost,127.0.0.1"
      write_env CSRF_TRUSTED_ORIGINS "$origin"
      write_env DJANGO_SECRET_KEY "$(random_token)"
      write_env POSTGRES_PASSWORD "$(random_token)"
      write_env DATA_ENCRYPTION_KEY "$(fernet_token)"
      write_env TLS_INTERNAL_AGENT_KEY "$(random_token)"
    else
      write_env HTTPS_PORT 443
      prompt protected "Hostname des geschützten Mandatsträgerportals" "gremien.localhost"
      prompt public "Hostname des öffentlichen Bürgerportals" "info.localhost"
      require_hostname PROTECTED_HOST "$protected"
      require_hostname PUBLIC_HOST "$public"
      same_dns_name "$protected" "$public" && die "Öffentliches und geschütztes Portal müssen getrennte Hosts erhalten."
      write_env PROTECTED_HOST "$protected"
      write_env PUBLIC_HOST "$public"
      write_env PROTECTED_SECRET_KEY "$(random_token)"
      write_env PUBLIC_SECRET_KEY "$(random_token)"
      write_env PROTECTED_DB_PASSWORD "$(random_token)"
      write_env PUBLIC_DB_PASSWORD "$(random_token)"
      write_env PROTECTED_DATA_ENCRYPTION_KEY "$(fernet_token)"
      write_env TLS_EXTERNAL_AGENT_KEY "$(random_token)"
    fi

    say "SMTP wird für Anmeldecodes benötigt. Kein Logging von Codes oder Passwörtern."
    prompt smtp_host "SMTP-Server (leer = nur vorbereiten, kein Deploy)" ""
    write_env SMTP_HOST "$smtp_host"
    if [[ -n "$smtp_host" ]]; then
      prompt smtp_mode "Transport (starttls oder ssl)" "starttls"
      [[ "$smtp_mode" == starttls || "$smtp_mode" == ssl ]] || die "SMTP nur mit STARTTLS oder TLS/SSL."
      default_port=587
      [[ "$smtp_mode" == ssl ]] && default_port=465
      prompt smtp_port "SMTP-Port" "$default_port"
      [[ "$smtp_port" =~ ^[0-9]{1,5}$ ]] || die "SMTP-Port ungültig."
      smtp_port=$((10#$smtp_port))
      (( smtp_port>=1 && smtp_port<=65535 )) || die "SMTP-Port ungültig."
      prompt smtp_user "SMTP-Benutzer" ""
      secret_prompt smtp_password "SMTP-Passwort"
      prompt smtp_from "Absenderadresse (E-Mail)" ""
      [[ "$smtp_from" == *"@"* && "$smtp_from" != *" "* ]] || die "Gültige SMTP-Absenderadresse erforderlich."
      write_env SMTP_PORT "$smtp_port"
      write_env SMTP_USER "$smtp_user"
      write_env SMTP_PASSWORD "$smtp_password"
      write_env SMTP_FROM "$smtp_from"
      if [[ "$smtp_mode" == ssl ]]; then
        write_env SMTP_STARTTLS false
        write_env SMTP_SSL true
      else
        write_env SMTP_STARTTLS true
        write_env SMTP_SSL false
      fi
      unset smtp_password
    fi

    if [[ "$STACK" == internal ]] && confirm "Optionalen IMAP-Rücklauf-Posteingang einrichten?"; then
      prompt imap_host "IMAP-Server" ""
      prompt imap_user "IMAP-Benutzer" ""
      secret_prompt imap_password "IMAP-Passwort"
      prompt imap_org "Organisations-ID (optional, später im Adminbereich)" ""
      write_env IMAP_HOST "$imap_host"
      write_env IMAP_PORT 993
      write_env IMAP_USER "$imap_user"
      write_env IMAP_PASSWORD "$imap_password"
      write_env IMAP_FOLDER INBOX
      write_env IMAP_ORGANIZATION "$imap_org"
      unset imap_password
    fi

    if confirm "Abgesicherten Austausch zwischen INTERNEM und EXTERNEM Host konfigurieren?"; then
      warn "UUID und zwei verschiedene Kanalschlüssel müssen auf BEIDEN Hosts übereinstimmen. Nur über sicheren Administrationsweg übertragen."
      if [[ "$STACK" == internal ]]; then
        write_env EXCHANGE_SOURCE "$(new_uuid)"
        write_env EXCHANGE_PROTECTED_KEY "$(random_token)"
        write_env EXCHANGE_PUBLIC_KEY "$(random_token)"
        prompt transfer_protected "HTTPS-Origin des geschützten Portals" "https://gremien.localhost"
        prompt transfer_public "HTTPS-Origin des öffentlichen Portals" "https://info.localhost"
        require_origin EXCHANGE_PROTECTED_URL "$transfer_protected"
        require_origin EXCHANGE_PUBLIC_URL "$transfer_public"
        write_env EXCHANGE_PROTECTED_URL "$transfer_protected"
        write_env EXCHANGE_PUBLIC_URL "$transfer_public"
        prompt exchange_ca "Vertrauenswürdiges CA-Zertifikat im internen Container (optional)" ""
        write_env EXCHANGE_CA_FILE "$exchange_ca"
      else
        prompt exchange_source "EXCHANGE_SOURCE UUID vom internen Host" ""
        secret_prompt exchange_protected "EXCHANGE_PROTECTED_KEY vom internen Host"
        secret_prompt exchange_public "EXCHANGE_PUBLIC_KEY vom internen Host"
        write_env EXCHANGE_SOURCE "$exchange_source"
        write_env EXCHANGE_PROTECTED_KEY "$exchange_protected"
        write_env EXCHANGE_PUBLIC_KEY "$exchange_public"
        unset exchange_protected exchange_public
      fi
    else
      warn "Datenaustausch ist deaktiviert; externe Portale erhalten ohne spätere Freigabe/Transfer keine Fachdaten."
    fi

    say "Sicherung nach bestehendem AES-256-GCM-Backupverfahren (separates Ziel, getrennter Schlüssel)."
    prompt BACKUP_TARGET "Absolutes Backupziel auf separatem Datenträger/Mount (leer = später)" ""
    if [[ -n "$BACKUP_TARGET" ]]; then
      [[ "$BACKUP_TARGET" == /* && "$BACKUP_TARGET" != "$ROOT" && "$BACKUP_TARGET" != "$ROOT/"* ]] || die "Separates absolutes Backupziel außerhalb des Repositorys wählen."
      prompt BACKUP_KEY_FILE "Absoluter Backup-Schlüsselpfad außerhalb des Repositorys" ""
      [[ "$BACKUP_KEY_FILE" == /* && "$BACKUP_KEY_FILE" != "$ROOT/"* ]] || die "Backup-Schlüsselpfad separat und absolut wählen."
      [[ "$BACKUP_KEY_FILE" != "$BACKUP_TARGET" && "$BACKUP_KEY_FILE" != "$BACKUP_TARGET/"* ]] || die "Sicherungsschlüssel nicht im Sicherungsziel aufbewahren."
      write_env BM_BACKUP_TARGET "$BACKUP_TARGET"
      write_env BM_BACKUP_KEY_FILE "$BACKUP_KEY_FILE"
    else
      warn "Ohne getrennte Sicherung ist keine Betriebsfreigabe möglich."
    fi

    # Validate exactly the same private configuration contract while the
    # newly entered values are still staged. A rejected draft must not become
    # the final file and prevent a corrected guided run; cleanup removes TMP_ENV.
    CURRENT_STEP="Konfigurationsentwurf prüfen"
    if ! require_private_env "$TMP_ENV" >/dev/null; then
      die "Konfigurationsentwurf ungültig. Keine endgültige .env angelegt; Eingaben prüfen."
    fi
    CURRENT_STEP="Konfiguration speichern"
    # No-clobber: selbst parallele Setups dürfen keine vorhandene .env ersetzen.
    if (set -C; cat "$TMP_ENV" > "$ENV_FILE"); then
      chmod 600 "$ENV_FILE"
      rm -f "$TMP_ENV"; TMP_ENV=""
      say "Private Konfiguration neu erstellt: $ENV_FILE (0600). Keine Zugangsdaten angezeigt."
    else
      die "Eine .env existiert bereits. Keine Schlüssel überschrieben."
    fi
  fi
fi

CURRENT_STEP="Konfigurationsprüfung"
require_private_env
if (( CONFIG_ONLY )); then
  print_config_check_hint
  exit 0
fi
if (( CHECK_ONLY )); then
  if command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
    compose config --quiet || die "Compose-Konfiguration fehlerhaft."
    say "Compose-Konfiguration gültig."
  else
    warn "Docker/Compose nicht vorhanden. Compose-Prüfung ausgelassen."
  fi
  exit 0
fi

CURRENT_STEP="Docker- und Betriebsprüfung"
# Ein fehlgeschlagener Erstkonto-Schritt lässt sich nachholen, ohne Images,
# Migrationen, Worker, TLS oder bestehende Daten zu ändern.
if (( INITIAL_USER_ONLY )); then
  require_initial_user_terminal
  check_compose
  if ! compose ps --status running --services | grep -qx db; then
    die "Die interne Datenbank läuft nicht. Zunächst den regulären Setup-Start abschließen; keine Migration bei laufender Installation ausführen."
  fi
  bootstrap_initial_user
  exit 0
fi
# Früher Fehler statt halbfertiger Datenbank, falls eine echte Installation
# ohne Terminal angestoßen wird. Konfiguration/Prüfmodi funktionieren headless.
if [[ "$STACK" == internal ]]; then require_initial_user_terminal; fi
# Compose prefers even explicitly empty environment variables over .env.
# Presence of a saved address is not proof that the real deployment receives it.
for mail_key in SMTP_HOST SMTP_FROM; do
  mail_source=".env"
  if [[ -v "$mail_key" ]]; then
    mail_value="${!mail_key}"
    mail_source="Shell-Umgebung"
  else
    mail_value="$(read_value "$mail_key")"
  fi
  if [[ ! "$mail_value" =~ [^[:space:]] ]]; then
    die "Vor echtem Deploy $mail_key setzen ($mail_source): ohne Mailversand keine sichere Anmeldung."
  fi
done
unset mail_key mail_source mail_value
check_compose
check_existing_services
if [[ "$STACK" == internal ]]; then
  dns_hint "$(read_value SITE_ADDRESS)"
else
  dns_hint "$(read_value PROTECTED_HOST)"
  dns_hint "$(read_value PUBLIC_HOST)"
fi
warn "Caddy nutzt im ausgelieferten Caddyfile 'tls internal'. Private Root-CA vor Browserverwendung auf Endgeräten vertrauenswürdig installieren."
warn "DNS, Firewall, ausgehenden SMTP-Zugang und die konfigurierten HTTP-/HTTPS-Hostports kontrollieren."
confirm "Erstinstallation ausführen? Zuerst werden Images gebaut, danach starten Datenbanken und Migrationen." || die "Deployment nicht gestartet."

CURRENT_STEP="Build"
say "Baue alle aktiven Dienst-Images einschließlich Web-Eingang und Hintergrunddiensten."
# Compose baut die aktiven Dienste der Zone; die Liste darf nicht hinter
# dem Stack zurückbleiben, sonst fällt ein Buildfehler erst nach Migrationen auf.
compose build || die "Ein Dienst-Image konnte nicht gebaut werden. Das Setup hat noch keine Datenbank gestartet und keine Migration ausgeführt."
compose build backup-tools || die "Das Sicherungs-Image konnte nicht gebaut werden. Das Setup hat noch keine Datenbank gestartet und keine Migration ausgeführt."

# Separate the failing phase and Docker exit status without printing arguments or secrets.
setup_stage() {
  local detail="$1" status
  shift
  if "$@"; then
    return 0
  else
    status=$?
  fi
  printf 'FEHLER [%s]: %s (Docker-Exitcode %s).\n' "$CURRENT_STEP" "$detail" "$status" >&2
  SHOW_STATUS_ON_ABORT=1
  exit "$status"
}

CURRENT_STEP="Datenbank"
if [[ "$STACK" == internal ]]; then
  setup_stage "Interne Datenbank nicht bereit" compose up -d --wait db
  CURRENT_STEP="Datenbankschema intern"
  setup_stage "Migration im Fachsystem fehlgeschlagen" compose run --rm -T --no-deps backend python manage.py migrate --noinput
  bootstrap_initial_user
else
  setup_stage "Externe Datenbanken nicht bereit" compose up -d --wait protected-db public-db
  CURRENT_STEP="Datenbankschema extern"
  setup_stage "Migration des geschützten Portals fehlgeschlagen" compose run --rm -T --no-deps protected python manage.py migrate --noinput
  setup_stage "Migration des öffentlichen Portals fehlgeschlagen" compose run --rm -T --no-deps public python manage.py migrate --noinput
  say "Externe Konten werden nicht lokal gebootstrapped; Provisionierung erfolgt ausschließlich intern."
fi

CURRENT_STEP="Dienststart"
setup_stage "Anwendungsdienste nicht vollständig gestartet" compose up -d --wait --no-build

CURRENT_STEP="Readiness"
apps=(backend)
[[ "$STACK" == external ]] && apps=(protected public)
for app in "${apps[@]}"; do
  setup_stage "Readiness für Dienst $app fehlgeschlagen" compose exec -T "$app" python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/ready/',timeout=10)"
  say "Bereit: $app (interne Django-DB-Bereitschaft)."
done

BACKUP_TARGET="$(read_value BM_BACKUP_TARGET)"
BACKUP_KEY_FILE="$(read_value BM_BACKUP_KEY_FILE)"
if [[ -n "$BACKUP_TARGET" && -n "$BACKUP_KEY_FILE" ]]; then
  CURRENT_STEP="Schlüssel zur verschlüsselten Sicherung"
  backup_key "$BACKUP_KEY_FILE"
  if [[ "$ENV_FILE" != "$ROOT/.env" ]]; then
    warn "Backup-Helfer liest .env im Repo. Mit --env-file abweichende Konfiguration: Erstbackup nur nach gesonderter Operator-Konfiguration."
  elif python3 -c "import cryptography" >/dev/null 2>&1; then
    if confirm "Jetzt eine erste verschlüsselte Sicherung mit dem vorhandenen Backup-Werkzeug ausführen?"; then
      CURRENT_STEP="Erstsicherung"
      python3 "$ROOT/ops/backup.py" backup --stack "$STACK" --target "$BACKUP_TARGET" --key-file "$BACKUP_KEY_FILE"
    fi
  else
    warn "Python-Paket cryptography fehlt auf dem Host. Backup-Werkzeug nach Installation der Ops-Abhängigkeit ausführen; kein Backup behauptet."
  fi
else
  warn "Sicherungsziel/Schlüssel fehlen. Vor echtem Einsatz getrennt konfigurieren und einen Restore praktisch erproben."
fi

say "Erstinstallation des Stacks '$STACK' erfolgreich gestartet; HTTP-Container-Readiness wurde geprüft."
warn "Dies ist KEINE Produktiv-, TLS-, Datenschutz-, Restore- oder Fachabnahme."
say "Nächste Schritte: Root-CA sicher exportieren, Browser-/DNS-/SMTP-Login prüfen, ggf. Datenaustausch und Backup/Restore testen."
say "Caddy-CA exportieren (nur öffentliches Zertifikat, NICHT den privaten Schlüssel):"
printf '  docker compose --env-file %q -f %q exec -T caddy cat /data/caddy/pki/authorities/local/root.crt > caddy-local-root.crt\n' "$ENV_FILE" "$COMPOSE_FILE" >&2
say "Betriebs- und Wiederherstellungsanleitung: docs/12-installation.md, docs/07-betrieb.md"
