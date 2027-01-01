"""Loopback-only real WSGI historical template fixture, no real records."""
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
from django.utils.formats import date_format
from django.views.static import serve
from config.urls import urlpatterns
from core.models import AccessGrant,Membership,Organization,Template,TemplateKind,User
from core.templates_service import archive
settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
call_command("migrate",verbosity=0)
org=Organization.objects.create(name="Fiktive Gemeinde",kind="municipality")
owner=User.objects.create_user(username="synthetic-owner",email="owner@example.invalid")
reader=User.objects.create_user(username="synthetic-reader",email="reader@example.invalid")
clerk=User.objects.create_user(username="synthetic-clerk",email="clerk@example.invalid")
contexts=[Membership.objects.create(organization=org,user=user,role=role)
    for user,role in ((owner,"author"),(reader,"member"),(clerk,"clerk"))]
kind=TemplateKind.objects.create(organization=org,name="Fiktive Vorlagenart")
current_text="Fiktiver aktueller Originalwortlaut\nNeue Zeile <tag> &"
obj=Template.objects.create(organization=org,kind=kind,author=owner,
    subject="Fiktive Beschlussvorlage",markdown=current_text,version=25)
other=Template.objects.create(organization=org,kind=kind,author=owner,
    subject="Fiktive leere Versionsliste",markdown="Fiktiver Text",version=1)
for target in (obj,other):
    AccessGrant.objects.create(organization=org,membership=contexts[1],resource_kind="template",
        resource_id=target.pk,actions=["read"],reason="Fiktive Leseberechtigung")
archives=[]
for number in range(1,25):
    author=User.objects.create_user(username=f"synthetic-archive-{number}",email=f"archive-{number}@example.invalid",
        first_name="Fiktiver" if number%2==0 else "",last_name=f"Archivautor {number:02d}" if number%2==0 else "")
    historic=Template.objects.get(pk=obj.pk)
    historic.version=number
    historic.markdown=f"FIKTIVER ARCHIVINHALT {number}\n"+"x"*99900+f"\nENDE ORIGINAL {number} <tag> &"
    historic.public_markdown=f"FIKTIVER ÖFFENTLICHER ARCHIVTEXT {number}\n"+"y"*99900+f"\nENDE ÖFFENTLICH {number}"
    row=archive(historic,author,f"Fiktive Begründung {number:02d}")
    archives.append({"number":number,"author":author.get_full_name() or author.email,"reason":row.reason,
        "digest":row.digest,"date":date_format(timezone.localtime(row.created_at),"DATETIME_FORMAT"),
        "compare":reverse("template_compare",args=[obj.pk,number])})
cases=[]
for context in contexts:
    client=Client()
    client.force_login(context.user)
    session=client.session
    session["context_id"]=str(context.pk)
    session.save()
    cases.append({"cookieName":settings.SESSION_COOKIE_NAME,"cookieValue":client.cookies[settings.SESSION_COOKIE_NAME].value,"role":context.role})
module=types.ModuleType("template_version_projection_fixture_urls")
module.urlpatterns=urlpatterns+[
    path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")}),
]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass
with make_server("127.0.0.1",8783,get_wsgi_application(),handler_class=QuietHandler) as server:
    # Private child-process pipe, not printed by JS.
    print(json.dumps({"cases":cases,"detail":reverse("template_detail",args=[obj.pk]),
        "empty":reverse("template_detail",args=[other.pk]),"archives":archives,
        "current":current_text}),flush=True)
    server.serve_forever()
