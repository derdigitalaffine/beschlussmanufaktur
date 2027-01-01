"""Loopback-only real WSGI app with in-memory synthetic link-picker data."""
import json
import os
import sys
import types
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
from core.models import Membership, Organization, Template, TemplateKind, TemplateLink, User
from core.templates_service import archive

# The only server is a loopback test fixture. Keep actual Django session and
# CSRF middleware, using HTTP cookies for this isolated server only.
settings.ALLOWED_HOSTS = ["localhost", "127.0.0.1"]
settings.SESSION_COOKIE_SECURE = False
settings.CSRF_COOKIE_SECURE = False
call_command("migrate", verbosity=0)

org = Organization.objects.create(name="Fiktive Gemeinde", kind="municipality")
author = User.objects.create_user(username="synthetic-link-browser", email="browser@example.invalid")
other = User.objects.create_user(username="synthetic-other-browser", email="other@example.invalid")
member = Membership.objects.create(user=author, organization=org, role="author")
kind = TemplateKind.objects.create(organization=org, name="Fiktive Beschlussvorlage")
existing = Template.objects.create(organization=org, kind=kind, author=author,
    subject="Fiktiver gemeinsamer Bezug", number="2027/41", reference="AZ-ALPHA",
    markdown="Synthetische Unterlage")
new = Template.objects.create(organization=org, kind=kind, author=author,
    subject="Fiktiver gemeinsamer Bezug", number="2027/42", reference="AZ-BETA",
    markdown="Synthetische Unterlage")
hidden = Template.objects.create(organization=org, kind=kind, author=other,
    subject="Nicht sichtbares Testziel", number="2027/99", reference="AZ-VERBORGEN",
    markdown="Nicht sichtbarer synthetischer Text")
sources = []
for number in range(3):
    source = Template.objects.create(organization=org, kind=kind, author=author,
        subject=f"Fiktive Ausgangsvorlage {number}", version=3, markdown="Unveränderter Originaltext")
    archive(source, author, "Fiktiver Archivstand")
    TemplateLink.objects.create(source=source, target=existing, description="Bestehender lesbarer Bezug")
    TemplateLink.objects.create(source=source, target=hidden, description="Nicht sichtbare Beziehungsnotiz")
    sources.append({
        "detail": reverse("template_detail", args=[source.pk]),
        "picker": reverse("template_link", args=[source.pk]),
    })

client = Client()
client.force_login(author)
session = client.session
session["context_id"] = str(member.pk)
session.save()

module = types.ModuleType("template_link_picker_fixture_urls")
module.urlpatterns = urlpatterns + [
    path("static/<path:path>", serve, {"document_root": str(ROOT / "backend" / "static")}),
]
sys.modules[module.__name__] = module
settings.ROOT_URLCONF = module.__name__

from wsgiref.simple_server import make_server, WSGIRequestHandler

class QuietHandler(WSGIRequestHandler):
    def log_message(self, format, *args):
        # Avoid dumping even synthetic cookie/request metadata to CI logs.
        pass

with make_server("127.0.0.1", 8773, get_wsgi_application(), handler_class=QuietHandler) as server:
    # Private child-process pipe; never printed by the JS test.
    print(json.dumps({"cookieName": settings.SESSION_COOKIE_NAME,
        "cookieValue": client.cookies[settings.SESSION_COOKIE_NAME].value,
        "sources": sources, "newId": str(new.pk), "hiddenId": str(hidden.pk)}), flush=True)
    server.serve_forever()
