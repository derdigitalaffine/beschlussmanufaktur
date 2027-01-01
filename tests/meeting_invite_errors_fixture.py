"""Actual internal WSGI invitation validation; synthetic records only."""
import json
import os
import sys
import types
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"backend"))
os.environ["DJANGO_SETTINGS_MODULE"]="config.test_settings"
os.environ["SERVER_ROLE"]="internal"
import django
django.setup()
from django.conf import settings
from django.core.management import call_command
from django.core.wsgi import get_wsgi_application
from django.test import Client
from django.urls import path,reverse
from django.utils import timezone
from django.views.static import serve
from config.urls import urlpatterns
from core.models import AuditEvent,InvitationDelivery,MeetingInvitation,Meeting,Mandate,Membership,Organization,RegistryRecord,User
from core.meetings_service import save_item
settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
call_command("migrate",verbosity=0)
cases=[]
versions={}
for i in range(3):
    org=Organization.objects.create(name=f"Fiktive Gemeinde {i}",kind="association")
    clerk=User.objects.create_user(username=f"synthetic-clerk-{i}",email=f"clerk-{i}@example.invalid")
    chair=User.objects.create_user(username=f"synthetic-chair-{i}",email=f"chair-{i}@example.invalid")
    member=User.objects.create_user(username=f"synthetic-member-{i}",email=f"member-{i}@example.invalid")
    context=Membership.objects.create(organization=org,user=clerk,role="clerk")
    Membership.objects.create(organization=org,user=chair,role="chair")
    Membership.objects.create(organization=org,user=member,role="member")
    committee=RegistryRecord.objects.create(organization=org,kind="committee",name="Fiktiver Rat")
    term=RegistryRecord.objects.create(organization=org,kind="term",name="Periode",
        starts_on=timezone.localdate()-timezone.timedelta(days=365),ends_on=timezone.localdate()+timezone.timedelta(days=365))
    function=RegistryRecord.objects.create(organization=org,kind="function",name="Ratsmitglied")
    Mandate.objects.create(committee=committee,term=term,function=function,user=member,starts_on=term.starts_on,ends_on=term.ends_on)
    meeting=Meeting.objects.create(organization=org,committee=committee,title=f"Fiktive Ratssitzung {i}",
        starts_at=timezone.now()+timezone.timedelta(days=10),ends_at=timezone.now()+timezone.timedelta(days=10,hours=2),
        location="Fiktives Rathaus",chair=chair,scribe=clerk,created_by=clerk,statutory_count=13)
    save_item(context,meeting.pk,meeting.version,{"title":"Fiktiver öffentlicher TOP","public_title":"","position":1,"public":True})
    meeting.refresh_from_db()
    save_item(context,meeting.pk,meeting.version,{"title":"Fiktiver nichtöffentlicher TOP","public_title":"Fiktiver Bekanntmachungstitel","position":1,"public":False})
    meeting.refresh_from_db()
    versions[meeting.pk]=meeting.version
    client=Client()
    client.force_login(clerk)
    session=client.session
    session["context_id"]=str(context.pk)
    session.save()
    cases.append({"cookieName":settings.SESSION_COOKIE_NAME,"cookieValue":client.cookies[settings.SESSION_COOKIE_NAME].value,
        "url":reverse("meeting_invite",args=[meeting.pk]),"version":meeting.version,"title":meeting.title})
module=types.ModuleType("meeting_invite_errors_fixture_urls")
module.urlpatterns=urlpatterns+[path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")})]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
application=get_wsgi_application()
def guarded_application(environ,start_response):
    response=application(environ,start_response)
    # After each actual invitation POST, fail if anything was issued, queued
    # or versioned. Fixtures use only in-memory data and .invalid recipients.
    if environ["REQUEST_METHOD"]=="POST":
        assert not MeetingInvitation.objects.exists(), "unexpected invitation"
        assert not InvitationDelivery.objects.exists(), "unexpected delivery"
        assert not AuditEvent.objects.filter(action="meeting.invited").exists(), "unexpected issue audit"
        assert all(m.state=="preparation" and m.version==versions[m.pk] for m in Meeting.objects.all()), "unexpected meeting mutation"
    return response
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass
with make_server("127.0.0.1",8801,guarded_application,handler_class=QuietHandler) as server:
    print(json.dumps({"cases":cases}),flush=True)
    server.serve_forever()
