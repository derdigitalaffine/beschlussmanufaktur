"""Loopback-only real public Django views with synthetic publication fixtures."""
import os
import sys
import types
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ["DJANGO_SETTINGS_MODULE"] = "config.test_settings"
os.environ["SERVER_ROLE"] = "public"
import django
django.setup()
from django.conf import settings
from django.core.management import call_command
from django.core.wsgi import get_wsgi_application
from django.urls import path
from django.views.static import serve
from config.urls import urlpatterns
from core.models import PublicRecord

settings.ALLOWED_HOSTS = ["localhost", "127.0.0.1"]
call_command("migrate", verbosity=0)
organization = uuid4()
for kind in ("meeting", "template", "minutes", "committee", "organization", "person"):
    PublicRecord.objects.create(id=uuid4(), organization_id=organization, kind=kind,
        title="Fiktiver gemeinsamer Betreff", body="Fiktiver öffentlicher Testtext")
PublicRecord.objects.create(id=uuid4(), organization_id=organization, kind="meeting",
    title="Fiktiver gemeinsamer Betreff", body="Fiktive Sitzungsunterlage",
    metadata={"starts_at": "2099-01-15T10:15:00+01:00",
        "ends_at": "2099-01-15T12:15:00+01:00",
        "location": "FiktiverRathausSitzungssaal" + "x" * 60})
module = types.ModuleType("public_reading_fixture_urls")
module.urlpatterns = urlpatterns + [
    path("static/<path:path>", serve, {"document_root": str(ROOT / "backend" / "static")}),
]
sys.modules[module.__name__] = module
settings.ROOT_URLCONF = module.__name__

from wsgiref.simple_server import make_server
with make_server("127.0.0.1", 8772, get_wsgi_application()) as server:
    print("READY", flush=True)
    server.serve_forever()
