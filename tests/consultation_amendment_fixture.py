"""Real loopback WSGI fixture for native local consultation amendment forms."""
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
from core.models import AccessGrant,Consultation,Membership,Organization,RegistryRecord,Template,TemplateKind,User
from core.templates_service import archive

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
    clerk_ctx=Membership.objects.create(organization=org,user=clerk,role="clerk")
    chair_ctx=Membership.objects.create(organization=org,user=chair,role="chair")
    kind=TemplateKind.objects.create(organization=org,name="Fiktive Vorlagenart")
    committee=RegistryRecord.objects.create(organization=org,kind="committee",name=f"Fiktives Gremium {i}")
    source=Template.objects.create(organization=org,kind=kind,author=clerk,
        subject=f"Fiktive Ausgangsvorlage {i}",number=f"2027/{41+i}",markdown="Unveränderter Originalwortlaut",
        public_markdown="Unveränderter öffentlicher Testtext",state="draft",version=3)
    target=Consultation.objects.create(template=source,committee=committee,position=1,
        may_amend=True,amendment="Bisherige lokale Ergänzung",version=4)
    other=Consultation.objects.create(template=source,committee=committee,position=2,
        may_amend=True,amendment="Andere lokale Ergänzung",version=7)
    archive(source,clerk,"Fiktiver Archivstand")
    if i==2:
        AccessGrant.objects.create(organization=org,membership=chair_ctx,resource_kind="template",
            resource_id=source.pk,actions=["read"],reason="Fiktive Leseberechtigung")
    def credentials(context):
        client=Client()
        client.force_login(context.user)
        session=client.session
        session["context_id"]=str(context.pk)
        session.save()
        return {"cookieName":settings.SESSION_COOKIE_NAME,
            "cookieValue":client.cookies[settings.SESSION_COOKIE_NAME].value}
    cases.append({"primary":credentials(clerk_ctx if i==0 else chair_ctx),
        "concurrent":credentials(clerk_ctx),"reader":credentials(clerk_ctx),
        "canRead":i!=1,"subject":source.subject,"number":source.number,"committee":committee.name,
        "edit":reverse("consultation_amendment",args=[target.pk]),
        "other":reverse("consultation_amendment",args=[other.pk]),
        "detail":reverse("template_detail",args=[source.pk])+"#beratungsfolge",
        "list":reverse("templates")})
module=types.ModuleType("consultation_amendment_fixture_urls")
module.urlpatterns=urlpatterns+[
    path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")}),
]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__

from wsgiref.simple_server import make_server,WSGIRequestHandler

class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass

with make_server("127.0.0.1",8779,get_wsgi_application(),handler_class=QuietHandler) as server:
    # Private child-process pipe, not printed by JS.
    print(json.dumps({"cases":cases}),flush=True)
    server.serve_forever()
