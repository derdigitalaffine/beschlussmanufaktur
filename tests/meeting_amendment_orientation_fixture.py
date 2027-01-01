"""Loopback-only real WSGI meeting-amendment fixture (no actual approval/mail)."""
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
from django.views.static import serve
from config.urls import urlpatterns
from core.models import AgendaItem,Mandate,Meeting,MeetingAmendment,Membership,Organization,RegistryRecord,User

settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
# HTTP on isolated loopback only; actual session/CSRF middleware stays enabled.
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
call_command("migrate",verbosity=0)

org=Organization.objects.create(name="Fiktive Gemeinde",kind="municipality")
clerk=User.objects.create_user(username="synthetic-amendment-clerk",email="clerk@example.invalid")
chair=User.objects.create_user(username="synthetic-amendment-chair",email="chair@example.invalid")
member=User.objects.create_user(username="synthetic-amendment-member",email="member@example.invalid")
clerk_ctx=Membership.objects.create(organization=org,user=clerk,role="clerk")
chair_ctx=Membership.objects.create(organization=org,user=chair,role="chair")
member_ctx=Membership.objects.create(organization=org,user=member,role="member")
committee=RegistryRecord.objects.create(organization=org,kind="committee",name="Fiktiver Rat")
today=timezone.localdate()
term=RegistryRecord.objects.create(organization=org,kind="term",name="Fiktive Wahlperiode",
    starts_on=today-timezone.timedelta(days=365),ends_on=today+timezone.timedelta(days=365))
function=RegistryRecord.objects.create(organization=org,kind="function",name="Fiktives Mitglied")
Mandate.objects.create(committee=committee,term=term,function=function,user=member,
    starts_on=term.starts_on,ends_on=term.ends_on)
starts=timezone.now()+timezone.timedelta(days=30)
meeting=Meeting.objects.create(organization=org,committee=committee,title="Fiktive Ratssitzung",
    starts_at=starts,ends_at=starts+timezone.timedelta(hours=2),location="Fiktiver Raum",
    chair=chair,scribe=clerk,created_by=clerk,statutory_count=13,state="invited",version=4)
item=AgendaItem.objects.create(meeting=meeting,title="Fiktiver TOP",position=1,proposed_by=clerk)
template_id=str(uuid4())
nested={"Hinweis":["Historischer Wert <mark> &",False,0,None],"Unbekannt":{"x":"y"}}
long_text="Fiktiver Originaltext\n"+"LangerText"*140
payloads=[
    ("correction",4,"pending",{"title":"Berichtigter fiktiver Titel <b> &","public_title":"",
       "public":False,"position":0,"markdown":long_text,"item_id":str(item.pk),
       "template_id":None,"starts_at":None,"ends_at":None,"Historisches <Feld>":nested}),
    ("urgent",4,"pending",{"title":"Fiktiver neuer Gegenstand","public":True,"position":2}),
    ("attachment",4,"pending",{"item_id":str(item.pk),"template_id":template_id}),
    ("remove",3,"pending",{"item_id":str(item.pk)}),
    ("reschedule",3,"approved",{"starts_at":"2027-01-15T13:15:00+01:00","ends_at":"2027-01-15T14:15:00+01:00"}),
    ("correction",3,"approved",["Alte Liste <u>",{"Wert":0}]),
]
changes=[]
for index,(kind,version,state,payload) in enumerate(payloads,1):
    row=MeetingAmendment.objects.create(meeting=meeting,kind=kind,base_version=version,state=state,
        reason=f"Fiktiver Nachtragsgrund {index}",data=payload,requested_by=clerk)
    changes.append({"reason":row.reason,"action":reverse("meeting_amendment_approve",args=[row.pk]),
        "current":state=="pending" and version==meeting.version,
        "state":"Genehmigt" if state=="approved" else "Zur Prüfung" if version==meeting.version else "Überholt"})
cases=[]
for context in (chair_ctx,clerk_ctx,chair_ctx,member_ctx):
    client=Client()
    client.force_login(context.user)
    session=client.session
    session["context_id"]=str(context.pk)
    session.save()
    cases.append({"cookieName":settings.SESSION_COOKIE_NAME,
        "cookieValue":client.cookies[settings.SESSION_COOKIE_NAME].value,"role":context.role})

module=types.ModuleType("meeting_amendment_orientation_fixture_urls")
module.urlpatterns=urlpatterns+[
    path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")}),
]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__

from wsgiref.simple_server import make_server,WSGIRequestHandler

class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass

with make_server("127.0.0.1",8778,get_wsgi_application(),handler_class=QuietHandler) as server:
    # Private child-process pipe, not printed by JS.
    print(json.dumps({"cases":cases,"detail":reverse("meeting_detail",args=[meeting.pk]),
        "changes":changes,"longText":long_text,"templateId":template_id,"itemId":str(item.pk),
        "nested":json.dumps(nested,ensure_ascii=False,indent=2),
        "legacy":json.dumps(payloads[-1][3],ensure_ascii=False,indent=2)}),flush=True)
    server.serve_forever()
