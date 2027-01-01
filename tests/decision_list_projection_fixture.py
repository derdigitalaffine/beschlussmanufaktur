"""Loopback-only real WSGI decision-list fixture with synthetic role-scoped decisions."""
import json
import os
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"backend"))
os.environ["DJANGO_SETTINGS_MODULE"]="config.test_settings"
os.environ["SERVER_ROLE"]="internal"

import django
django.setup()
from django.conf import settings
from django.core.management import call_command
from django.core.wsgi import get_wsgi_application
from django.test import Client
from django.urls import path, reverse
from django.utils import timezone
from django.views.static import serve
from config.urls import urlpatterns
from core.models import (
    AgendaItem,Decision,Mandate,Meeting,Membership,Organization,
    RegistryRecord,User,Vote,
)

settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
# HTTP on isolated loopback only; actual session/CSRF middleware stays enabled.
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
call_command("migrate",verbosity=0)

cases=[]
for number,role in enumerate(("clerk","member","author")):
    org=Organization.objects.create(name=f"Fiktive Gemeinde {number}",kind="municipality")
    foreign=Organization.objects.create(name=f"Fiktive Nachbargemeinde {number}",kind="municipality")
    clerk=User.objects.create_user(username=f"synthetic-decision-clerk-{role}",email=f"clerk-{role}@example.invalid")
    chair=User.objects.create_user(username=f"synthetic-decision-chair-{role}",email=f"chair-{role}@example.invalid")
    staff=User.objects.create_user(username=f"synthetic-decision-staff-{role}",email=f"staff-{role}@example.invalid",
        first_name="Fiktive",last_name="Zuständigkeit")
    member=User.objects.create_user(username=f"synthetic-decision-member-{role}",email=f"member-{role}@example.invalid")
    clerk_context=Membership.objects.create(organization=org,user=clerk,role="clerk")
    Membership.objects.create(organization=org,user=chair,role="chair")
    staff_context=Membership.objects.create(organization=org,user=staff,role="author")
    member_context=Membership.objects.create(organization=org,user=member,role="member")
    context={"clerk":clerk_context,"member":member_context,"author":staff_context}[role]
    user=context.user
    committee=RegistryRecord.objects.create(organization=org,kind="committee",name="Fiktiver Rat")
    alt_committee=RegistryRecord.objects.create(organization=org,kind="committee",name="Anderes fiktives Gremium")
    foreign_committee=RegistryRecord.objects.create(organization=foreign,kind="committee",name="Fiktiver Nachbarrat")
    today=timezone.localdate()
    term=RegistryRecord.objects.create(organization=org,kind="term",name="Fiktive Wahlperiode",
        starts_on=today-timezone.timedelta(days=365),ends_on=today+timezone.timedelta(days=365))
    function=RegistryRecord.objects.create(organization=org,kind="function",name="Fiktives Mitglied")
    Mandate.objects.create(committee=committee,term=term,function=function,user=member,
        starts_on=term.starts_on,ends_on=term.ends_on)
    starts=timezone.now()-timezone.timedelta(days=20)
    def meeting(organization,selected_committee,title):
        return Meeting.objects.create(organization=organization,committee=selected_committee,title=title,
            starts_at=starts,ends_at=starts+timezone.timedelta(hours=2),location="Fiktiver Raum",
            chair=chair,scribe=clerk,created_by=clerk,state="invited",statutory_count=13,
            rules={"synthetic":"Nicht projizierte Sitzungsregel "*1000},
            public_notice="Nicht projizierte Bekanntmachung "*100)
    main=meeting(org,committee,"Fiktive Ratssitzung")
    alt=meeting(org,alt_committee,"Nicht lesbare fiktive Sitzung")
    outside_meeting=meeting(foreign,foreign_committee,"Fremde Körperschaft Sitzung")
    large="Nicht projizierter fiktiver Archivinhalt "*2300
    def row(index,chosen_meeting=main,assigned=True,title=None):
        item=AgendaItem.objects.create(meeting=chosen_meeting,title=title or f"Fiktiver TOP {index:02}",
            position=index+1,markdown=large,frozen_template={"synthetic":large},proposed_by=clerk)
        vote=Vote.objects.create(meeting=chosen_meeting,item=item,wording=large,
            mode="manual",state="confirmed",opened_version=chosen_meeting.version,
            options=[large],electorate=[large],result={"synthetic":large})
        return Decision.objects.create(vote=vote,
            wording=f"Fiktiver Beschluss {index:02} "+"Wortlaut "*500+"Straßenende",
            result={"synthetic":large},progress="Fiktiver historischer Sachstand",
            chair_confirmation="Fiktiver Prüfvermerk",confirmed_by=clerk,
            responsible=staff if assigned else None,due_on=today+timezone.timedelta(days=index-2),
            version=3)
    visible=[row(i) for i in range(27)]
    hidden=row(90,alt,False,"Nicht lesbarer fiktiver TOP") if role!="clerk" else None
    outsider=row(91,outside_meeting,False,"Fremde Körperschaft TOP")
    client=Client()
    client.force_login(user)
    session=client.session
    session["context_id"]=str(context.pk)
    session.save()
    cases.append({
        "cookieName":settings.SESSION_COOKIE_NAME,
        "cookieValue":client.cookies[settings.SESSION_COOKIE_NAME].value,
        "role":role,
        "first":reverse("decision",args=[visible[0].pk]),
        "second":reverse("decision",args=[visible[1].pk]),
        "last":reverse("decision",args=[visible[-1].pk]),
        "secondLast":reverse("decision",args=[visible[-2].pk]),
        "hidden":reverse("decision",args=[hidden.pk]) if hidden else "",
        "outside":reverse("decision",args=[outsider.pk]),
    })

module=types.ModuleType("decision_list_projection_fixture_urls")
module.urlpatterns=urlpatterns+[
    path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")}),
]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__

from wsgiref.simple_server import make_server, WSGIRequestHandler

class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass

with make_server("127.0.0.1",8777,get_wsgi_application(),handler_class=QuietHandler) as server:
    # Private child-process pipe; not printed by JS.
    print(json.dumps({"cases":cases,"list":reverse("decisions")}),flush=True)
    server.serve_forever()
