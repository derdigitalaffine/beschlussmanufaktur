"""Actual internal member desk. Synthetic workspaces only."""
import json
import os
import sys
import types
from datetime import datetime,UTC,timedelta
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
from core.models import Meeting,Notification,WorkspaceEntry
from core.test_meetings import MeetingFixture
settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
call_command("migrate",verbosity=0)
fixture=MeetingFixture()
fixture.client=Client()
fixture.setUp()
first=fixture.meeting
start=datetime(2026,12,20,10,tzinfo=UTC)
first.title="Gleichnamige Beratung"
first.starts_at=start
first.ends_at=start+timedelta(hours=2)
first.location="Raum A"
first.state="invited"
first.save()
meetings=[first]
for i in range(1,9):
    meetings.append(Meeting.objects.create(
        organization=fixture.org,committee=fixture.committee,
        title="Gleichnamige Beratung" if i==1 else f"Weitere Sitzung {i}",
        starts_at=start+timedelta(days=i),ends_at=start+timedelta(days=i,hours=2),
        location="Raum B" if i==1 else "Rathaus",chair=fixture.chair,scribe=fixture.clerk,
        created_by=fixture.clerk,state="invited"))
for i,meeting in enumerate(meetings):
    WorkspaceEntry.objects.create(owner=fixture.clerk,context=fixture.c,kind="meeting",resource_id=meeting.pk,
        favorite=i<2,viewed_at=start-timedelta(minutes=i))
Notification.objects.bulk_create([Notification(user=fixture.clerk,text=f"Ungelesener Hinweis {i}",path="/mein-bereich/") for i in range(21)])
Notification.objects.create(user=fixture.clerk,text="Gelesener Hinweis",path="/mein-bereich/",read_at=timezone.now())
cases=[]
for role,user,context in (("clerk",fixture.clerk,fixture.c),("member",fixture.member,fixture.m)):
    client=Client()
    client.force_login(user)
    session=client.session
    session["context_id"]=str(context.pk)
    session.save()
    cases.append({"cookieName":settings.SESSION_COOKIE_NAME,"cookieValue":client.cookies[settings.SESSION_COOKIE_NAME].value,"role":role})
module=types.ModuleType("member_desk_orientation_fixture_urls")
module.urlpatterns=urlpatterns+[path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")})]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass
with make_server("127.0.0.1",8794,get_wsgi_application(),handler_class=QuietHandler) as server:
    print(json.dumps({"cases":cases,"url":reverse("member_desk"),"meetings":[reverse("meeting_detail",args=[m.pk]) for m in meetings]}),flush=True)
    server.serve_forever()
