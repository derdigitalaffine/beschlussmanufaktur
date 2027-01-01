"""Real internal WSGI calendar and follow-up views; synthetic data only."""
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
from core.models import Meeting,MeetingGuest,Membership,User
from core.test_meetings import MeetingFixture
from core.minutes_service import create,change
settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
call_command("migrate",verbosity=0)
fixture=MeetingFixture()
fixture.client=Client()
fixture.setUp()
first=fixture.meeting
guest=User.objects.create_user(username="synthetic-public-guest",email="guest@example.invalid")
guest_context=Membership.objects.create(user=guest,organization=fixture.org,role="member")
meetings=[]
for i,(state,label) in enumerate((("finished","Beendet"),("protocol_review","Niederschrift in Bearbeitung"),("approved","Niederschrift genehmigt"))):
    obj=first if i==0 else Meeting.objects.create(organization=fixture.org,committee=fixture.committee,
        title=f"Fiktive Sitzung {i}",starts_at=first.starts_at+timezone.timedelta(days=i),
        ends_at=first.ends_at+timezone.timedelta(days=i),location="Rathaus",chair=fixture.chair,
        scribe=fixture.clerk,created_by=fixture.clerk,statutory_count=13)
    obj.title=f"Fiktive Sitzung {i}"
    obj.save(update_fields=["title"])
    fixture.meeting=obj
    MeetingGuest.objects.create(meeting=obj,membership=guest_context,expires_at=timezone.now()+timezone.timedelta(days=30),private=False)
    fixture.item()
    fixture.item(False)
    fixture.invite()
    obj.refresh_from_db()
    obj.state="finished"
    obj.save(update_fields=["state"])
    if i:
        minutes=create(fixture.c,obj.pk,obj.version)
        if i==2:
            minutes.refresh_from_db()
            change(fixture.c,minutes.pk,minutes.version,"scribe_check")
            minutes.refresh_from_db()
            change(fixture.h,minutes.pk,minutes.version,"chair_check")
        minutes.refresh_from_db()
        assert minutes.published_version is None
    obj.refresh_from_db()
    assert obj.state==state
    meetings.append({"state":state,"label":label,"title":obj.title,"detail":reverse("meeting_detail",args=[obj.pk]),
        "minutes":reverse("minutes",args=[obj.pk]),"version":obj.version})
cases=[]
for role,user,context in (("clerk",fixture.clerk,fixture.c),("member",fixture.member,fixture.m),("guest",guest,guest_context)):
    client=Client()
    client.force_login(user)
    session=client.session
    session["context_id"]=str(context.pk)
    session.save()
    cases.append({"cookieName":settings.SESSION_COOKIE_NAME,"cookieValue":client.cookies[settings.SESSION_COOKIE_NAME].value,"role":role})
module=types.ModuleType("meeting_followup_orientation_fixture_urls")
module.urlpatterns=urlpatterns+[path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")})]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass
with make_server("127.0.0.1",8789,get_wsgi_application(),handler_class=QuietHandler) as server:
    print(json.dumps({"cases":cases,"meetings":meetings,"listing":reverse("meetings")}),flush=True)
    server.serve_forever()
