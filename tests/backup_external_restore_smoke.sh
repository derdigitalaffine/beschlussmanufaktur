#!/usr/bin/env bash
# GitHub runner only: no ports or real settings, two unique disposable projects.
set -euo pipefail
[[ "${GITHUB_ACTIONS:-}" == true ]] || {
  echo "Dieser Restore-Smoke ist nur für isolierte GitHub-CI-Runner vorgesehen." >&2
  exit 2
}
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd "$root"
work=$(mktemp -d)
nonce=$(openssl rand -hex 8)
source_project="bm-external-restore-$nonce-source"
target_project="bm-external-restore-$nonce-target"

# Both this script and ops/backup.py use the same test project and no .env file.
export COMPOSE_DISABLE_ENV_FILE=1
unset COMPOSE_ENV_FILES COMPOSE_PROFILES
export PROTECTED_SECRET_KEY="external-test-protected-only-$(openssl rand -hex 32)"
export PUBLIC_SECRET_KEY="external-test-public-only-$(openssl rand -hex 32)"
export PROTECTED_DB_PASSWORD="$(openssl rand -hex 24)"
export PUBLIC_DB_PASSWORD="$(openssl rand -hex 24)"
export PROTECTED_HOST=gremien.localhost PUBLIC_HOST=info.localhost
export PROTECTED_DATA_ENCRYPTION_KEY="" EXCHANGE_SOURCE="" EXCHANGE_PROTECTED_KEY="" EXCHANGE_PUBLIC_KEY=""
export SMTP_HOST="" SMTP_USER="" SMTP_PASSWORD="" SMTP_FROM=""

compose() { docker compose -f "$root/compose.external.yaml" "$@"; }
cleanup() {
  compose -p "$source_project" down -v >/dev/null 2>&1 || true
  compose -p "$target_project" down -v >/dev/null 2>&1 || true
  rm -rf -- "$work"
}
trap cleanup EXIT

export COMPOSE_PROJECT_NAME="$source_project"
compose build protected public backup-tools restore-tools
compose up -d --wait protected-db public-db
for role in protected public; do
  compose run --rm --no-deps "$role" python manage.py migrate --noinput >/dev/null
done

compose run --rm --no-deps protected python manage.py shell -c '
from datetime import timedelta
from pathlib import Path
from uuid import uuid4
from django.utils import timezone
from core.models import ExchangeState, ExternalDocument, Meeting, Membership, Minutes, Organization, RegistryRecord, User
from core.session_transfer import prepare_return
ExternalDocument.objects.create(id=uuid4(), organization_id=uuid4(), title="Geschützte CI-Vorlage",
                                markdown="Nur geschützte Testdaten", version=7)
Path("/app/data/restore-fixture.bin").write_bytes(b"protected files fixture")
organization = Organization.objects.create(name="CI-Testkörperschaft", kind="association", is_test_data=True)
clerk = User.objects.create_user(username="ci-return-clerk", email="ci-return@example.invalid")
context = Membership.objects.create(user=clerk, organization=organization, role="clerk")
committee = RegistryRecord.objects.create(organization=organization, kind="committee", name="CI-Testgremium")
start = timezone.now() - timedelta(hours=2)
meeting = Meeting.objects.create(
    organization=organization, committee=committee, title="CI-Rückgabe wartet",
    starts_at=start, ends_at=start + timedelta(hours=1), location="CI-Testort",
    chair=clerk, scribe=clerk, created_by=clerk, state="finished", leading_server="protected",
    authority_base=7, version=9, permission_snapshot={str(context.pk): ["protocol"]},
)
Minutes.objects.create(meeting=meeting, markdown="Noch nicht zurückgegebenes CI-Protokoll.")
ExchangeState.objects.create(channel="protected", revision=7, received_at=timezone.now())
change = prepare_return(context, meeting, meeting.version)
assert change.state == "pending" and change.base_version == 7
'
compose run --rm --no-deps public python manage.py shell -c '
from uuid import uuid4
from core.models import PublicRecord
PublicRecord.objects.create(id=uuid4(), organization_id=uuid4(), kind="template",
                            title="Öffentliche CI-Vorlage", body="Öffentliche Testdaten", version=3)
'
compose run --rm --no-deps restore-tools python -c '
from pathlib import Path
Path("/backup/caddy/restore-fixture.bin").write_bytes(b"caddy storage fixture")
Path("/backup/tls/restore-fixture.bin").write_bytes(b"tls runtime fixture")
'
# Only the two application services and their databases run; no published Caddy ports.
compose up -d --wait protected public
umask 077
openssl rand -base64 32 > "$work/backup.key"
python ops/backup.py backup --stack external --target "$work/backups" --key-file "$work/backup.key"
archives=("$work"/backups/bm-external-*.bmbak)
[[ "${#archives[@]}" == 1 && -s "${archives[0]}" ]]
archive=${archives[0]}
for role in protected public; do
  [[ "$(compose exec -T "$role" python manage.py maintenance status)" == off ]]
done

export COMPOSE_PROJECT_NAME="$target_project"
# Real negative case: restore must not create data in protected-db while public-db is missing.
compose up -d --wait protected-db
if python ops/backup.py restore --stack external --archive "$archive" --destination "$work/missing-db" --key-file "$work/backup.key" --apply >"$work/missing-db.log" 2>&1; then
  echo "Der Restore-Guard hat eine fehlende öffentliche Datenbank nicht gesperrt." >&2
  exit 1
fi
grep -Fq 'Fehlende Datenbankdienste: public-db.' "$work/missing-db.log"
[[ -s "$work/missing-db/manifest.json" ]]
[[ "$(compose ps --services --status running)" == protected-db ]]
[[ "$(compose exec -T protected-db psql -U beschlussmanufaktur -d protected -Atc "SELECT count(*) FROM pg_tables WHERE schemaname='public'")" == 0 ]]
printf 'External restore: missing public-db refused before protected data was written.\n'

compose up -d --wait protected-db public-db
python ops/backup.py restore --stack external --archive "$archive" --destination "$work/verified" --key-file "$work/backup.key" --apply

compose run --rm --no-deps protected python manage.py shell -c '
from hashlib import sha256
import json
from pathlib import Path
from django.conf import settings
from core.maintenance import enabled
from core.models import ExchangeState, ExternalDocument, Membership, PublicRecord, SessionReturn
assert settings.SERVER_ROLE == "protected" and enabled()
assert ExternalDocument.objects.get(title="Geschützte CI-Vorlage").version == 7
assert not PublicRecord.objects.exists()
assert Path("/app/data/restore-fixture.bin").read_bytes() == b"protected files fixture"
change = SessionReturn.objects.select_related("meeting", "requested_by").get(meeting__title="CI-Rückgabe wartet")
assert change.state == "pending" and change.base_version == 7 and change.reviewed_by_id is None
assert change.meeting.state == "return_pending" and change.meeting.leading_server == "protected"
assert change.meeting.version == 10 and change.bundle["version"] == 9
assert ExchangeState.objects.get(channel="protected").revision == 7
assert change.bundle["state"] == "finished" and change.bundle["meeting_id"] == str(change.meeting_id)
assert change.digest == sha256(json.dumps(change.bundle, sort_keys=True).encode()).hexdigest()
assert change.requested_by.email == "ci-return@example.invalid"
assert Membership.objects.filter(pk=change.context_id, user=change.requested_by,
                                 organization=change.meeting.organization, role="clerk").exists()
assert len(change.bundle["tables"]["minutes"]) == 1
assert change.bundle["tables"]["minutes"][0]["markdown"] == "Noch nicht zurückgegebenes CI-Protokoll."
'
compose run --rm --no-deps public python manage.py shell -c '
from pathlib import Path
from django.conf import settings
from core.maintenance import enabled
from core.models import ExternalDocument, Meeting, PublicRecord, SessionReturn
assert settings.SERVER_ROLE == "public" and enabled()
assert PublicRecord.objects.get(title="Öffentliche CI-Vorlage").version == 3
assert not ExternalDocument.objects.exists() and not Meeting.objects.exists()
assert not SessionReturn.objects.exists()
assert not Path("/app/data/restore-fixture.bin").exists()
'
compose run --rm --no-deps backup-tools python -c '
from pathlib import Path
assert Path("/backup/caddy/restore-fixture.bin").read_bytes() == b"caddy storage fixture"
assert Path("/backup/tls/restore-fixture.bin").read_bytes() == b"tls runtime fixture"
'
# Only target databases are running: specifically exercise the nonempty DB guard.
if python ops/backup.py restore --stack external --archive "$archive" --destination "$work/rejected" --key-file "$work/backup.key" --apply >"$work/rejected.log" 2>&1; then
  echo "Der Restore-Guard hat eine belegte Datenbank nicht gesperrt." >&2
  exit 1
fi
grep -Fq 'Zieldatenbank nicht leer' "$work/rejected.log"
printf 'External restore: isolated protected/public data, pending return, maintenance flags, files and TLS/Caddy volume markers verified.\n'
