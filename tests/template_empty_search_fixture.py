"""Loopback-only real WSGI worklist fixture with synthetic role-scoped templates and search reset."""
import json
import os
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ["DJANGO_SETTINGS_MODULE"] = "config.test_settings"
os.environ["SERVER_ROLE"] = "internal"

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
    Consultation, Mandate, Membership, Organization, RegistryRecord,
    ReviewStep, Template, TemplateKind, TemplateParticipant, User,
)
from core.templates_service import archive
from django.http import JsonResponse
from core.models import AuditEvent

settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
# HTTP on isolated loopback only; actual session/CSRF middleware stays enabled.
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
call_command("migrate",verbosity=0)

cases=[]
for number,role in enumerate(("author","reviewer","member")):
    org=Organization.objects.create(name=f"Fiktive Gemeinde {number}",kind="municipality")
    foreign=Organization.objects.create(name=f"Fiktive Nachbargemeinde {number}",kind="municipality")
    user=User.objects.create_user(username=f"synthetic-worklist-{role}",email=f"{role}@example.invalid")
    clerk=User.objects.create_user(username=f"synthetic-worklist-clerk-{role}",email=f"clerk-{role}@example.invalid")
    context=Membership.objects.create(organization=org,user=user,role=role)
    Membership.objects.create(organization=org,user=clerk,role="clerk")
    kind=TemplateKind.objects.create(organization=org,name="Fiktive Beschlussvorlage",
        initial_markdown="Konfigurierte Vorgabe "*4000)
    foreign_kind=TemplateKind.objects.create(organization=foreign,name="Andere Vorlagenart")
    unit=RegistryRecord.objects.create(organization=org,kind="unit",name="Fiktiver Fachbereich",
        details="Fiktive interne Beschreibung "*60)
    committee=RegistryRecord.objects.create(organization=org,kind="committee",name="Fiktiver Rat")
    if role=="member":
        today=timezone.localdate()
        term=RegistryRecord.objects.create(organization=org,kind="term",name="Fiktive Wahlperiode",
            starts_on=today-timezone.timedelta(days=365),ends_on=today+timezone.timedelta(days=365))
        function=RegistryRecord.objects.create(organization=org,kind="function",name="Fiktives Mitglied")
        Mandate.objects.create(committee=committee,term=term,function=function,user=user,
            starts_on=term.starts_on,ends_on=term.ends_on)
    state="ready" if role=="member" else "review"
    def row(subject, nr, reference, **kwargs):
        attrs=dict(organization=org,kind=kind,author=clerk,unit=unit,subject=subject,number=nr,
            reference=reference,classification="restricted",state=state,
            markdown="Synthetischer interner Volltext "*2800+"\n\nOriginal-Endmarke vollständig",
            public_markdown="Synthetische getrennte öffentliche Fassung "*2000,
            fields={"extra":"Synthetisches Zusatzfeld "*100},version=2)
        attrs.update(kwargs)
        return Template.objects.create(**attrs)
    visible=[]
    for i in range(4):
        name=("Brücke & Rathaus #2","A+B/2027",f"Fiktive weitere Vorlage {i:02}",f"Fiktive weitere Vorlage {i:02}")[i]
        obj=row(name,f"2027/{41+i:02}",f"AZ & {41+i:02}",
            author=user if role=="author" else clerk,
            classification="committee" if role=="member" else "restricted")
        if role=="reviewer":
            ReviewStep.objects.create(template=obj,version=obj.version,name="Fiktive Prüfung",
                group=1,role="reviewer",assigned=context)
        if role=="member":
            Consultation.objects.create(template=obj,committee=committee)
        if i<2:
            archive(obj,obj.author,"Fiktive Archivfassung")
        visible.append(obj)
    hidden=row("Nicht sichtbarer Brücke & Rathaus #2 A+B/2027","2027/99","AZ-VERBORGEN")
    outsider=row("Fremde Körperschaft Brücke & Rathaus #2 A+B/2027","2027/77","AZ-FREMD",
        organization=foreign,kind=foreign_kind,unit=None,author=user)
    client=Client()
    client.force_login(user)
    session=client.session
    session["context_id"]=str(context.pk)
    session.save()
    cases.append({
        "cookieName":settings.SESSION_COOKIE_NAME,
        "cookieValue":client.cookies[settings.SESSION_COOKIE_NAME].value,
        "role":role,"state":state,
        "first":reverse("template_detail",args=[visible[0].pk]),
        "second":reverse("template_detail",args=[visible[1].pk]),
        "hidden":reverse("template_detail",args=[hidden.pk]),
        "outside":reverse("template_detail",args=[outsider.pk]),
    })

def snapshot():
    return (list(Template.objects.order_by("pk").values()),list(ReviewStep.objects.order_by("pk").values()),list(Consultation.objects.order_by("pk").values()),AuditEvent.objects.count())
before=snapshot()
def state(request):return JsonResponse({"unchanged":snapshot()==before})
module=types.ModuleType("template_empty_search_fixture_urls")
module.urlpatterns=urlpatterns+[
    path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")}),path("__fixture__/state/",state),
]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__

from wsgiref.simple_server import make_server, WSGIRequestHandler

class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass

with make_server("127.0.0.1",8820,get_wsgi_application(),handler_class=QuietHandler) as server:
    # Private child-process pipe, not printed by JS.
    print(json.dumps({"cases":cases,"list":reverse("templates")}),flush=True)
    server.serve_forever()
