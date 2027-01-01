"""Loopback-only real WSGI administrative forms with synthetic records."""
import json
import os
import sys
import types
from datetime import date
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
from core.models import Mandate,Membership,Organization,OrganizationRelation,RegistryRecord,User
settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
call_command("migrate",verbosity=0)
cases=[]
for i in range(3):
    org=Organization.objects.create(name=f"Fiktive Gemeinde {i}",kind="municipality")
    other=Organization.objects.create(name=f"Fiktiver Verband {i}",kind="association")
    admin=User.objects.create_user(username=f"synthetic-version-admin-{i}",email=f"admin-{i}@example.invalid")
    context=Membership.objects.create(user=admin,organization=org,role=Membership.Role.ORGANIZATION_ADMIN)
    Membership.objects.create(user=admin,organization=other,role=Membership.Role.ORGANIZATION_ADMIN)
    record=RegistryRecord.objects.create(organization=org,kind="room",name="Fiktiver Raum")
    committee=RegistryRecord.objects.create(organization=org,kind="committee",name="Fiktiver Rat")
    term=RegistryRecord.objects.create(organization=org,kind="term",name="Fiktive Amtszeit",
        starts_on=date(2026,1,1),ends_on=date(2027,12,31))
    function=RegistryRecord.objects.create(organization=org,kind="function",name="Fiktives Amt")
    mandate=Mandate.objects.create(committee=committee,term=term,function=function,user=admin,
        starts_on=date(2026,1,1),ends_on=date(2027,12,31))
    relation=OrganizationRelation.objects.create(source=org,target=other,description="Fiktive Beziehung")
    client=Client()
    client.force_login(admin)
    session=client.session
    session["context_id"]=str(context.pk)
    session.save()
    cases.append({"cookieName":settings.SESSION_COOKIE_NAME,"cookieValue":client.cookies[settings.SESSION_COOKIE_NAME].value,
        "registry":reverse("registry"),
        "forms":[
            {"type":"record","url":reverse("registry_edit",args=["record",record.pk]),"field":"name",
             "original":record.name,"draft":"Eingegebener neuer Raum"},
            {"type":"mandate","url":reverse("registry_edit",args=["mandate",mandate.pk]),"field":"starts_on",
             "original":"2026-01-01","draft":"2026-01-02"},
            {"type":"structure","url":reverse("structure"),"field":"name",
             "original":org.name,"draft":"Eingegebene neue Gemeinde"},
            {"type":"relation","url":reverse("relation_edit",args=[relation.pk]),"field":"description",
             "original":relation.description,"draft":"Eingegebene neue Beziehung"},
        ]})
module=types.ModuleType("hidden_form_feedback_fixture_urls")
module.urlpatterns=urlpatterns+[
    path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")}),
]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass
with make_server("127.0.0.1",8784,get_wsgi_application(),handler_class=QuietHandler) as server:
    # Private child-process pipe, not printed by JS.
    print(json.dumps({"cases":cases}),flush=True)
    server.serve_forever()
