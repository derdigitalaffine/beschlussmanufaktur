"""Actual internal WSGI template-kind list/editor. Synthetic records only."""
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
from django.views.static import serve
from config.urls import urlpatterns
from core.models import Membership,Organization,TemplateKind,User
settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
call_command("migrate",verbosity=0)
cases=[]
for i in range(3):
    advanced=i==2
    org=Organization.objects.create(name=f"Fiktive Gemeinde {i}",kind="association",advanced_enabled=advanced)
    admin=User.objects.create_user(username=f"synthetic-kind-admin-{i}",email=f"kind-{i}@example.invalid",advanced_mode=advanced)
    context=Membership.objects.create(user=admin,organization=org,role="organization_admin")
    standard=TemplateKind.objects.create(organization=org,name="Standardart")
    custom=TemplateKind.objects.create(organization=org,name="Eigene Art",initial_markdown="## Vorlage",four_eyes=True,
        fields=[{"key":"bedarf","label":"Besonderer Bedarf","type":"boolean","required":True},
                {"key":"hinweis","label":"Hinweis","type":"text","required":False}],
        workflow=[{"name":"Fachprüfung A","role":"reviewer","group":1},
                  {"name":"Fachprüfung B","role":"reviewer","group":1,"condition":{"field":"bedarf","equals":True}},
                  {"name":"Interne Bereitstellung","role":"clerk"}])
    client=Client()
    client.force_login(admin)
    session=client.session
    session["context_id"]=str(context.pk)
    session.save()
    cases.append({"cookieName":settings.SESSION_COOKIE_NAME,"cookieValue":client.cookies[settings.SESSION_COOKIE_NAME].value,
        "advanced":advanced,"standard":reverse("kind_edit",args=[standard.pk]),"custom":reverse("kind_edit",args=[custom.pk]),"org":org.name})
other=Organization.objects.create(name="Andere Gemeinde",kind="association")
TemplateKind.objects.create(organization=other,name="Nicht in dieser Liste")
module=types.ModuleType("kind_configuration_summary_fixture_urls")
module.urlpatterns=urlpatterns+[path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")})]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass
with make_server("127.0.0.1",8795,get_wsgi_application(),handler_class=QuietHandler) as server:
    print(json.dumps({"cases":cases,"list":reverse("kind_list")}),flush=True)
    server.serve_forever()
