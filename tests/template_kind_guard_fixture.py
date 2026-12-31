"""Loopback-only Chromium fixture; actual GETs rendered by an authorized synthetic Django client."""
import os
import sys
from http.server import HTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ["DJANGO_SETTINGS_MODULE"] = "config.test_settings"
os.environ["SERVER_ROLE"] = "internal"
import django
django.setup()
from django.conf import settings
from django.core.management import call_command
from django.test import Client
from core.models import Membership, Organization, TemplateKind, User

settings.ALLOWED_HOSTS = ["testserver", "localhost", "127.0.0.1"]
call_command("migrate", verbosity=0)
org = Organization.objects.create(name="Musterverwaltung", kind="association")
user = User.objects.create_user(username="kind-guard-browser", email="guard-browser@example.org")
member = Membership.objects.create(user=user, organization=org, role="author")
TemplateKind.objects.create(organization=org, name="Andere Fachvorlage", initial_markdown="Neue Vorgabe")
client = Client()
client.force_login(user)
session = client.session
session["context_id"] = str(member.pk)
session.save()


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT / "backend"), **kwargs)

    def do_GET(self):
        path = urlsplit(self.path).path
        if path.startswith("/static/"):
            return super().do_GET()
        if path != "/vorlagen/neu/":
            return self.send_error(404)
        response = client.get(self.path)
        self.send_response(response.status_code)
        self.send_header("Content-Type", response["Content-Type"])
        self.send_header("Content-Length", str(len(response.content)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(response.content)


with HTTPServer(("127.0.0.1", 8769), Handler) as server:
    print("READY", flush=True)
    server.serve_forever()
