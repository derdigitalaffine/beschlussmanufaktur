"""Actual internal WSGI default kind; synthetic records only."""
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
from core.models import TemplateKind,Membership,Organization,User
from core.templates_service import DEFAULT_TEXT
settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
call_command("migrate",verbosity=0)
cases=[]
for i in range(4):
    org=Organization.objects.create(name=f"Fiktive Gemeinde {i}",kind="municipality")
    user=User.objects.create_user(username=f"synthetic-kind-{i}",email=f"kind-{i}@example.invalid")
    context=Membership.objects.create(organization=org,user=user,role="author")
    kind=None
    if i<3:
        kind=TemplateKind.objects.create(organization=org,name="Beschlussvorlage",
            fields=[{"key":"fachtext","label":"Fiktiver Pflichtnachweis","type":"text","required":True}],
            initial_markdown="## Eigener Vorlagentext "+str(i),workflow=[{"name":"Fachprüfung","role":"reviewer","group":1}],four_eyes=True)
    client=Client()
    client.force_login(user)
    session=client.session
    session["context_id"]=str(context.pk)
    session.save()
    cases.append({"cookieName":settings.SESSION_COOKIE_NAME,"cookieValue":client.cookies[settings.SESSION_COOKIE_NAME].value,
        "kind":str(kind.pk) if kind else "default:Beschlussvorlage","configured":bool(kind),
        "initial":kind.initial_markdown if kind else DEFAULT_TEXT,"org":org.name})
module=types.ModuleType("default_kind_consistency_fixture_urls")
module.urlpatterns=urlpatterns+[path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")})]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass
with make_server("127.0.0.1",8798,get_wsgi_application(),handler_class=QuietHandler) as server:
    print(json.dumps({"cases":cases,"url":reverse("template_new")}),flush=True)
    server.serve_forever()
