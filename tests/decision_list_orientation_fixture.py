"""Actual internal decision worklist, synthetic read-only navigation fixture."""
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
from django.views.static import serve
from config.urls import urlpatterns
from core.models import Meeting
from core.test_decision_list_orientation import DecisionListOrientationTests
settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
call_command("migrate",verbosity=0)
fixture=DecisionListOrientationTests()
fixture.client=Client()
fixture.setUp()
first=fixture.meeting
start=datetime(2026,12,1,10,tzinfo=UTC)
first.title="Reguläre Beratung"
first.starts_at=start
first.ends_at=start+timedelta(hours=2)
first.state="invited"
first.save()
second=Meeting.objects.create(organization=fixture.org,committee=fixture.committee,title=first.title,
    starts_at=start+timedelta(days=1),ends_at=start+timedelta(days=1,hours=2),
    location="Rathaus",chair=fixture.chair,scribe=fixture.clerk,created_by=fixture.clerk,state="invited")
query="Straße & Bau #1"
ids=[]
for i in range(27):
    meeting=second if i==0 else first
    title="Bericht" if i<2 else f"Fiktiver TOP {i}"
    d=fixture.make_decision(meeting,title,query,1 if i==0 else i)
    ids.append(str(d.pk))
fixture.make_decision(first,"Anderer TOP","Nicht passender Sachstand",28)
cases=[]
for role,user,context in (("clerk",fixture.clerk,fixture.c),("member",fixture.member,fixture.m)):
    client=Client()
    client.force_login(user)
    session=client.session
    session["context_id"]=str(context.pk)
    session.save()
    cases.append({"cookieName":settings.SESSION_COOKIE_NAME,"cookieValue":client.cookies[settings.SESSION_COOKIE_NAME].value,"role":role})
module=types.ModuleType("decision_list_orientation_fixture_urls")
module.urlpatterns=urlpatterns+[path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")})]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass
with make_server("127.0.0.1",8793,get_wsgi_application(),handler_class=QuietHandler) as server:
    print(json.dumps({"cases":cases,"url":reverse("decisions"),"query":query,"ids":ids}),flush=True)
    server.serve_forever()
