"""Loopback-only real WSGI registry fixture; synthetic scoped admin contexts."""
import json
import os
import sys
import types
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ["DJANGO_SETTINGS_MODULE"] = "config.test_settings"
os.environ["SERVER_ROLE"] = "internal"

import django
django.setup()
from django.conf import settings
from django.core.management import call_command
from django.core.wsgi import get_wsgi_application
from django.test import Client
from django.urls import path, reverse
from django.views.static import serve
from config.urls import urlpatterns
from core.models import Mandate, Membership, Organization, RegistryRecord, User

settings.ALLOWED_HOSTS = ["localhost", "127.0.0.1"]
# HTTP on isolated loopback only; actual session/CSRF middleware stays enabled.
settings.SESSION_COOKIE_SECURE = False
settings.CSRF_COOKIE_SECURE = False
call_command("migrate", verbosity=0)

cases = []
for number in range(3):
    org = Organization.objects.create(name=f"Fiktive Verwaltung {number}", kind="association")
    other = Organization.objects.create(name=f"Fiktive Partnergemeinde {number}", kind="municipality")
    admin = User.objects.create_user(username=f"synthetic-registry-browser-{number}",
        email=f"registry-{number}@example.invalid")
    context = Membership.objects.create(user=admin, organization=org, role="organization_admin")
    Membership.objects.create(user=admin, organization=other, role="organization_admin")
    def record(kind, name, **kwargs):
        return RegistryRecord.objects.create(organization=org, kind=kind, name=name, **kwargs)
    term = record("term", "Fiktive Wahlperiode", starts_on=date(2027,1,1), ends_on=date(2030,12,31))
    committee = record("committee", "Fiktiver Rat")
    function = record("function", "Fiktive Funktion")
    person = record("person", "Fiktive Testperson")
    record("faction", "Fiktive Fraktion")
    record("unit", "Fiktiver Fachbereich")
    active = record("room", "Fiktiver Ratssaal")
    archived = record("room", "Fiktiver Ratssaal", archived=True,
        starts_on=date(2020,1,1), ends_on=date(2026,12,31))
    hidden = RegistryRecord.objects.create(organization=other, kind="room",
        name="Nicht in dieser Körperschaft angebotener Ratssaal", archived=True)
    mandate = Mandate.objects.create(
        committee=committee, term=term, function=function, person=person,
        starts_on=term.starts_on, ends_on=term.ends_on)
    client = Client()
    client.force_login(admin)
    session=client.session
    session["context_id"]=str(context.pk)
    session.save()
    cases.append({
        "cookieName":settings.SESSION_COOKIE_NAME,
        "cookieValue":client.cookies[settings.SESSION_COOKIE_NAME].value,
        "archived":reverse("registry_edit", args=["record",archived.pk]),
        "active":reverse("registry_edit", args=["record",active.pk]),
        "hidden":reverse("registry_edit", args=["record",hidden.pk]),
        "mandate":reverse("registry_edit", args=["mandate",mandate.pk]),
        "partner":str(other.pk),
    })

module=types.ModuleType("registry_record_filters_fixture_urls")
module.urlpatterns=urlpatterns+[
    path("static/<path:path>", serve, {"document_root":str(ROOT/"backend"/"static")}),
]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__

from wsgiref.simple_server import make_server, WSGIRequestHandler

class QuietHandler(WSGIRequestHandler):
    def log_message(self, format, *args):
        pass

with make_server("127.0.0.1",8774,get_wsgi_application(),handler_class=QuietHandler) as server:
    # Private child-process pipe, not printed by JS.
    print(json.dumps({"cases":cases,"registry":reverse("registry")}),flush=True)
    server.serve_forever()
