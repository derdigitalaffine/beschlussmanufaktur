"""Real loopback WSGI personal invitation-list fixture, no invitation delivery."""
import hashlib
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
from core.models import InvitationDelivery,Mandate,Meeting,MeetingInvitation,Membership,Organization,RegistryRecord,User

settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
# Synthetic HTTP loopback only; actual session and CSRF middleware remain engaged.
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
call_command("migrate",verbosity=0)
cases=[]
for i in range(3):
    org=Organization.objects.create(name=f"Fiktive Gemeinde {i}",kind="municipality")
    clerk=User.objects.create_user(username=f"synthetic-clerk-{i}",email=f"clerk-{i}@example.invalid")
    chair=User.objects.create_user(username=f"synthetic-chair-{i}",email=f"chair-{i}@example.invalid")
    member=User.objects.create_user(username=f"synthetic-member-{i}",email=f"member-{i}@example.invalid")
    contexts=[Membership.objects.create(organization=org,user=user,role=role)
        for user,role in ((clerk,"clerk"),(member,"member"),(chair,"chair"))]
    primary=contexts[i]
    alternate=Membership.objects.create(organization=org,user=primary.user,role="organization_admin")
    committee=RegistryRecord.objects.create(organization=org,kind="committee",name="Fiktiver Rat")
    today=timezone.localdate()
    term=RegistryRecord.objects.create(organization=org,kind="term",name="Fiktive Wahlperiode",
        starts_on=today-timezone.timedelta(days=365),ends_on=today+timezone.timedelta(days=365))
    function=RegistryRecord.objects.create(organization=org,kind="function",name="Fiktives Mitglied")
    Mandate.objects.create(committee=committee,term=term,function=function,user=member,
        starts_on=term.starts_on,ends_on=term.ends_on)
    starts=timezone.now()+timezone.timedelta(days=30)
    meeting=Meeting.objects.create(organization=org,committee=committee,title="Fiktive aktuelle Sitzung",
        starts_at=starts,ends_at=starts+timezone.timedelta(hours=2),location="Fiktiver aktueller Raum",
        chair=chair,scribe=clerk,created_by=clerk,statutory_count=13,state="invited",version=4)
    rows=[]
    def create_delivery(revision,context,letter=False,seen=False,delivered=False):
        global_archive={"title":"Fiktiver Gesamtarchivstand","unused":"FIKTIVER GLOBALARCHIVINHALT "+"x"*200000}
        invitation=MeetingInvitation.objects.create(meeting=meeting,revision=revision,snapshot=global_archive,
            digest=hashlib.sha256(json.dumps(global_archive,sort_keys=True).encode()).hexdigest(),
            reason="Fiktiver interner Versandgrund",issued_by=clerk)
        old=starts-timezone.timedelta(days=revision)
        personal={"context_id":str(context.pk),"id":str(meeting.pk),
            "title":f"Fiktiver persönlicher Versandstand {revision}","starts_at":old.isoformat(),
            "ends_at":(old+timezone.timedelta(hours=2)).isoformat(),"location":"Fiktiver Versandort"}
        if letter:personal["letter"]={"fictitious":True}
        delivery=InvitationDelivery.objects.create(invitation=invitation,user=context.user,snapshot=personal,
            delivered_at=timezone.now() if delivered else None,seen_at=timezone.now() if seen else None,
            error="Fiktiver Transporthinweis" if revision==23 else "")
        return {"revision":revision,"letter":letter,"seen":seen,"delivered":delivered,
            "ics":reverse("meeting_invitation_download",args=[invitation.pk,"ics"]),
            "letterUrl":reverse("meeting_invitation_download",args=[invitation.pk,"anschreiben"]),
            "pdf":reverse("meeting_invitation_download",args=[invitation.pk,"pdf"]),
            "seenUrl":reverse("meeting_invitation_seen",args=[delivery.pk]),
            "title":personal["title"],"dtstart":old.astimezone(__import__("datetime").timezone.utc).strftime("%Y%m%dT%H%M%SZ")}
    for revision in range(1,25):
        rows.append(create_delivery(revision,primary,letter=revision%2==0,seen=revision%3==0,delivered=revision%2==0))
    excluded=[create_delivery(80,alternate),create_delivery(81,contexts[(i+1)%3])]
    def credentials(context):
        client=Client()
        client.force_login(context.user)
        session=client.session
        session["context_id"]=str(context.pk)
        session.save()
        return {"cookieName":settings.SESSION_COOKIE_NAME,"cookieValue":client.cookies[settings.SESSION_COOKIE_NAME].value}
    cases.append({"primary":credentials(primary),"other":credentials(contexts[(i+1)%3]),
        "empty":credentials(contexts[(i+2)%3]),"role":primary.role,
        "detail":reverse("meeting_detail",args=[meeting.pk]),"rows":rows,"excluded":excluded,"meetingId":str(meeting.pk)})
module=types.ModuleType("invitation_list_projection_fixture_urls")
module.urlpatterns=urlpatterns+[
    path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")}),
]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__

from wsgiref.simple_server import make_server,WSGIRequestHandler

class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass

with make_server("127.0.0.1",8780,get_wsgi_application(),handler_class=QuietHandler) as server:
    # Private child-process pipe, not printed by JS.
    print(json.dumps({"cases":cases}),flush=True)
    server.serve_forever()
