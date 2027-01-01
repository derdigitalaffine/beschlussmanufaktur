"""Actual protected-role WSGI registry list; synthetic records only."""
import json
import os
import sys
import types
from pathlib import Path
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
from core.models import ExchangeState,RegistryRecord,AccessGrant,Membership,Organization,User
settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
call_command("migrate",verbosity=0)
ExchangeState.objects.create(channel="protected",revision=1,received_at=timezone.now())
cases=[]
long_body="Fiktiver Anfang & <Beispiel>\n"+"LangerText"*180+"\nFiktives Ende."
for i in range(4):
    org=Organization.objects.create(name=f"Fiktive Gemeinde {i}",kind="municipality")
    user=User.objects.create_user(username=f"synthetic-record-{i}",email=f"record-{i}@example.invalid")
    context=Membership.objects.create(organization=org,user=user,role="member")
    def add(name,kind,version,details="",actions=(),archived=False,revoked=False):
        obj=RegistryRecord.objects.create(organization=org,name=name,kind=kind,details=details,version=version,archived=archived)
        if actions:
            AccessGrant.objects.create(organization=org,membership=context,resource_kind="registry",resource_id=obj.pk,actions=list(actions),reason="Fiktive Zuweisung")
        if revoked:
            AccessGrant.objects.create(organization=org,membership=context,resource_kind="registry",resource_id=obj.pk,actions=["edit"],reason="Fiktive beendete Zuweisung",revoked_at=timezone.now())
        return {"name":name,"kind":obj.get_kind_display(),"version":version,"body":details,"url":reverse("propose",args=[obj.pk]),"edit":"edit" in actions}
    visible=[]
    if i<3:
        visible=[add("Fiktiver Rat","committee",7,long_body,["read"],revoked=True),
            add("Fiktiver Rat","room",3,actions=["read","edit"]),
            add("Zweite fiktive Einheit","unit",1,"Weitere Beschreibung",["read","edit"])]
    hidden=[add("Nicht bereitgestellt A","room",91,actions=["edit"]),
        add("Nicht bereitgestellt B","room",92),
        add("Nicht bereitgestellt C","room",93,actions=["read","edit"],archived=True)]
    client=Client()
    client.force_login(user)
    session=client.session
    session["context_id"]=str(context.pk)
    session.save()
    cases.append({"cookieName":settings.SESSION_COOKIE_NAME,"cookieValue":client.cookies[settings.SESSION_COOKIE_NAME].value,
        "visible":visible,"hidden":hidden,"org":org.name})
module=types.ModuleType("external_records_orientation_fixture_urls")
module.urlpatterns=urlpatterns+[path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")})]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass
with make_server("127.0.0.1",8797,get_wsgi_application(),handler_class=QuietHandler) as server:
    print(json.dumps({"cases":cases,"url":reverse("external_records")}),flush=True)
    server.serve_forever()
