"""Actual isolated protected-role WSGI routes, synthetic proposals only."""
import json
import os
import sys
import types
from pathlib import Path
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"backend"))
os.environ["DJANGO_SETTINGS_MODULE"]="config.test_settings"
os.environ["SERVER_ROLE"]="protected"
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
from core.models import AccessGrant,ExchangeState,ExternalDocument,Membership,Organization,RegistryRecord,User
settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
call_command("migrate",verbosity=0)
ExchangeState.objects.create(channel="protected",revision=1,received_at=timezone.now())
cases=[]
for i in range(3):
    org=Organization.objects.create(name=f"Fiktive Gemeinde {i}",kind="municipality")
    user=User.objects.create_user(username=f"synthetic-proposer-{i}",email=f"proposal-{i}@example.invalid")
    context=Membership.objects.create(organization=org,user=user,role="member")
    record=RegistryRecord.objects.create(organization=org,kind="committee",name=f"Fiktives Gremium {i}",
        details="Freigegebener Stammdatenstand",version=7)
    AccessGrant.objects.create(organization=org,membership=context,resource_kind="registry",
        resource_id=record.pk,actions=["read","edit"],reason="Synthetische Testzuweisung")
    document=ExternalDocument.objects.create(id=uuid4(),organization_id=org.pk,title=f"Fiktive Vorlage {i}",
        number="2026/41",version=7,markdown="Freigegebener Vorlagenstand",
        permissions={str(context.pk):["read","edit"]})
    client=Client()
    client.force_login(user)
    session=client.session
    session["context_id"]=str(context.pk)
    session.save()
    cases.append({"cookieName":settings.SESSION_COOKIE_NAME,"cookieValue":client.cookies[settings.SESSION_COOKIE_NAME].value,
        "forms":[{"entry":reverse("external_records"),"url":reverse("propose",args=[record.pk]),
        "heading":"Intern zu prüfender Änderungsvorschlag","back":"Zurück zu den Unterlagen","field":"Änderungsvorschlag",
        "original":record.details,"title":record.name,"versionField":"base_version"},
        {"entry":reverse("replica_document",args=[document.pk]),"url":reverse("replica_propose",args=[document.pk]),
        "heading":"Vorlagenänderung vorschlagen","back":"Zurück zur Vorlage","field":"Änderungsvorschlag (Markdown)",
        "original":document.markdown,"title":document.title,"versionField":"version"}]})
module=types.ModuleType("protected_proposal_fixture_urls")
module.urlpatterns=urlpatterns+[path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")})]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass
with make_server("127.0.0.1",8787,get_wsgi_application(),handler_class=QuietHandler) as server:
    print(json.dumps({"cases":cases}),flush=True)
    server.serve_forever()
