"""Loopback-only real WSGI agenda-form fixture with synthetic meetings."""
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
from django.utils import timezone
from django.views.static import serve
from config.urls import urlpatterns
from core.models import (
    AgendaItem, Meeting, Membership, Organization, RegistryRecord,
    Template, TemplateKind, TemplateParticipant, User,
)
from core.templates_service import archive

settings.ALLOWED_HOSTS = ["localhost", "127.0.0.1"]
# HTTP on isolated loopback only; actual session/CSRF middleware stays enabled.
settings.SESSION_COOKIE_SECURE = False
settings.CSRF_COOKIE_SECURE = False
call_command("migrate", verbosity=0)

cases = []
for number in range(3):
    org = Organization.objects.create(name=f"Fiktive Gemeinde {number}", kind="municipality")
    clerk = User.objects.create_user(username=f"synthetic-agenda-clerk-{number}", email=f"clerk-{number}@example.invalid")
    chair = User.objects.create_user(username=f"synthetic-agenda-chair-{number}", email=f"chair-{number}@example.invalid")
    Membership.objects.create(organization=org, user=clerk, role="clerk")
    member = Membership.objects.create(organization=org, user=chair, role="chair")
    committee = RegistryRecord.objects.create(organization=org, kind="committee", name="Fiktiver Rat")
    starts = timezone.now() + timezone.timedelta(days=30)
    meeting = Meeting.objects.create(organization=org, committee=committee,
        title="Fiktive Planungssitzung", starts_at=starts, ends_at=starts+timezone.timedelta(hours=2),
        chair=chair, scribe=clerk, created_by=clerk, statutory_count=13)
    def top(title, pos, public=True, **kwargs):
        return AgendaItem.objects.create(meeting=meeting, title=title, position=pos,
            public=public, public_title="" if public else "Fiktiver neutraler Bekanntmachungstitel",
            proposed_by=clerk, **kwargs)
    first = top("Erster öffentlicher Gegenstand", 10)
    public = top("Weiterer öffentlicher Gegenstand", 40)
    private = top("Erster nichtöffentlicher Gegenstand", 5, False)
    parent = top("Weiterer nichtöffentlicher Gegenstand", 35, False)
    removed = top("Entfernter Gegenstand", 1, removed=True)
    kind = TemplateKind.objects.create(organization=org, name="Fiktive Beschlussvorlage")
    def template(number, version, reference, **kwargs):
        return Template.objects.create(organization=org, kind=kind, author=clerk,
            number=number, version=version, reference=reference, subject="Fiktiver gemeinsamer Betreff",
            markdown="Synthetische Unterlage", classification="restricted", **kwargs)
    visible = template("2027/41", 3, "AZ-ALPHA", state="ready")
    selected = template("2027/42", 5, "AZ-BETA", state="ready")
    hidden = template("2027/99", 1, "AZ-VERBORGEN", state="ready")
    draft = template("2027/88", 1, "AZ-ENTWURF", state="draft")
    for item in (visible, selected, hidden, draft):
        archive(item, clerk, "Fiktiver Archivstand")
    for item in (visible, selected, draft):
        TemplateParticipant.objects.create(template=item, membership=member, actions=["read"])
    client=Client()
    client.force_login(chair)
    session=client.session
    session["context_id"]=str(member.pk)
    session.save()
    cases.append({
        "cookieName":settings.SESSION_COOKIE_NAME,
        "cookieValue":client.cookies[settings.SESSION_COOKIE_NAME].value,
        "detail":reverse("meeting_detail", args=[meeting.pk]),
        "add":reverse("meeting_agenda_new", args=[meeting.pk]),
        "parent":str(parent.pk), "public":str(public.pk),
        "first":str(first.pk), "private":str(private.pk), "removed":str(removed.pk),
        "selected":str(selected.pk), "visible":str(visible.pk),
        "hidden":str(hidden.pk), "draft":str(draft.pk),
    })

module=types.ModuleType("agenda_choice_labels_fixture_urls")
module.urlpatterns=urlpatterns+[
    path("static/<path:path>", serve, {"document_root":str(ROOT/"backend"/"static")}),
]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__

from wsgiref.simple_server import make_server, WSGIRequestHandler

class QuietHandler(WSGIRequestHandler):
    def log_message(self, format, *args):
        pass

with make_server("127.0.0.1",8775,get_wsgi_application(),handler_class=QuietHandler) as server:
    # Private child-process pipe, not printed by JS.
    print(json.dumps({"cases":cases}),flush=True)
    server.serve_forever()
