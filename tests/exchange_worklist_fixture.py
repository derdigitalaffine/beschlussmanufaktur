"""Loopback-only real WSGI administrative transfer worklist fixtures; no transfer."""
import json
import os
import sys
import types
from pathlib import Path
from uuid import uuid4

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
from config.urls import urlpatterns
from django.views.static import serve
from core.models import Membership,Organization,RegistryRecord,RemoteChange,TransferBatch,User
settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
call_command("migrate",verbosity=0)
now=timezone.now().replace(microsecond=0)
contexts=[]
for i in range(3):
    org=Organization.objects.create(name=f"Fiktive Gemeinde {i}",kind="municipality")
    admin=User.objects.create_user(username=f"synthetic-transfer-admin-{i}",email=f"admin-{i}@example.invalid")
    ctx=Membership.objects.create(user=admin,organization=org,role=Membership.Role.ORGANIZATION_ADMIN)
    contexts.append(ctx)
def proposal(context,label,offset,state="pending"):
    target=RegistryRecord.objects.create(organization=context.organization,kind="room",name="Fiktiver Raum")
    obj=RemoteChange.objects.create(organization_id=context.organization_id,resource_id=target.pk,
        actor_id=context.user_id,context_id=context.pk,base_version=target.version,
        content="FIKTIVER PLATZHALTER <tag> &\n"+"x"*99800+"\nFIKTIVES ENDE",
        reason=label,state=state)
    stamp=now+timezone.timedelta(seconds=offset)
    RemoteChange.objects.filter(pk=obj.pk).update(created_at=stamp)
    return {"id":str(obj.pk),"label":label,"sort":stamp.timestamp(),
        "created":timezone.localtime(stamp).strftime("%d.%m.%Y, %H:%M"),
        "review":reverse("review_remote",args=[obj.pk]),"resource":str(target.pk),"version":target.version}
rows=[proposal(contexts[0],f"Fiktiver Prüfvorgang {i:02d}",i%3) for i in range(24)]
rows.sort(key=lambda x:(-x["sort"],x["id"]))
other=proposal(contexts[1],"Fiktiver anderer Kontext",1)
accepted=proposal(contexts[0],"Fiktiv abgeschlossener Eintrag",1,state="accepted")
batches=[]
for i in range(1,23):
    batch=TransferBatch.objects.create(channel="public" if i%2 else "protected",revision=i,
        payload={"synthetic":"FIKTIVER TRANSFERINHALT"},attempts=3 if i==21 else 0,
        delivered_at=now if i==22 else None,error="Fiktiver Transportfehler" if i==21 else "Fiktiver alter Fehler" if i==22 else "")
    stamp=now+timezone.timedelta(seconds=i//2)
    TransferBatch.objects.filter(pk=batch.pk).update(created_at=stamp)
    batches.append({"id":str(batch.pk),"revision":i,"sort":stamp.timestamp(),"created":timezone.localtime(stamp).strftime("%d.%m.%Y, %H:%M"),
        "attempts":batch.attempts,"delivered":timezone.localtime(now).strftime("%d.%m.%Y, %H:%M") if i==22 else "",
        "channel":"Öffentlicher Bereich" if i%2 else "Geschützter Bereich",
        "status":"Übertragung bestätigt" if i==22 else "Nicht bestätigt · Fehler vermerkt" if i==21 else "Bestätigung ausstehend"})
batches.sort(key=lambda x:(-x["sort"],x["id"]))
cases=[]
for context in contexts:
    client=Client()
    client.force_login(context.user)
    session=client.session
    session["context_id"]=str(context.pk)
    session.save()
    cases.append({"cookieName":settings.SESSION_COOKIE_NAME,"cookieValue":client.cookies[settings.SESSION_COOKIE_NAME].value})
module=types.ModuleType("exchange_worklist_fixture_urls")
module.urlpatterns=urlpatterns+[
    path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")}),
]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass
with make_server("127.0.0.1",8785,get_wsgi_application(),handler_class=QuietHandler) as server:
    # Private child-process pipe, not printed by JS.
    print(json.dumps({"cases":cases,"rows":rows,"other":other,"accepted":accepted,
        "batches":batches[:20],"url":reverse("exchange")}),flush=True)
    server.serve_forever()
