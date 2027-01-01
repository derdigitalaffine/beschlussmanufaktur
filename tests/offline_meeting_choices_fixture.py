"""Actual internal WSGI identity/list and static offline shell. Synthetic records only."""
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
from django.urls import path
from django.utils import timezone
from django.views.static import serve
from config.urls import urlpatterns
from core.test_offline_meeting_choices import OfflineMeetingChoicesTests
settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
call_command("migrate",verbosity=0)
fixture=OfflineMeetingChoicesTests()
fixture.client=Client()
fixture.setUp()
# Stable planned windows in a real running clock; boundary values independently
# covered by the existing Django tests with a frozen clock.
fixture.now=timezone.now().replace(microsecond=0)-timezone.timedelta(minutes=2)
expected=fixture.examples()
allowed=(expected[1],expected[2],expected[3],expected[4],expected[6],expected[7],*expected[8:])
cases=[]
with timezone.override("Europe/Berlin"):
    for role,user,context,rows in (
        ("clerk",fixture.clerk,fixture.c,expected),
        ("member",fixture.member,fixture.m,allowed),
    ):
        client=Client()
        client.force_login(user)
        session=client.session
        session["context_id"]=str(context.pk)
        session.save()
        cases.append({"cookieName":settings.SESSION_COOKIE_NAME,"cookieValue":client.cookies[settings.SESSION_COOKIE_NAME].value,
            "role":role,"options":fixture.labels(rows)})
module=types.ModuleType("offline_meeting_choices_fixture_urls")
module.urlpatterns=urlpatterns+[path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")})]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass
with make_server("127.0.0.1",8790,get_wsgi_application(),handler_class=QuietHandler) as server:
    print(json.dumps({"cases":cases}),flush=True)
    server.serve_forever()
