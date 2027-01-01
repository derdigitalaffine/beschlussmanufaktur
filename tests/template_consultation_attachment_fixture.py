"""Loopback-only real WSGI template and synthetic attachment fixtures."""
import hashlib
import json
import os
import sys
import tempfile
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
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.core.wsgi import get_wsgi_application
from django.test import Client
from django.urls import path,reverse
from django.utils import timezone
from django.views.static import serve
from config.urls import urlpatterns
from core.models import AccessGrant,Attachment,Consultation,Membership,Organization,RegistryRecord,Template,TemplateKind,User
from core.templates_service import archive,template_access

settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
media=tempfile.TemporaryDirectory(prefix="bm-synthetic-attachments-")
settings.MEDIA_ROOT=media.name
call_command("migrate",verbosity=0)
cases=[]
long_text="Fiktive Ergänzung <eins>\nZweite Zeile "+"x"*500
for i in range(3):
    org=Organization.objects.create(name=f"Fiktive Gemeinde {i}",kind="municipality")
    owner=User.objects.create_user(username=f"synthetic-owner-{i}",email=f"owner-{i}@example.invalid")
    reader=User.objects.create_user(username=f"synthetic-reader-{i}",email=f"reader-{i}@example.invalid")
    owner_ctx=Membership.objects.create(organization=org,user=owner,role="author")
    reader_ctx=Membership.objects.create(organization=org,user=reader,role="member")
    kind=TemplateKind.objects.create(organization=org,name="Fiktive Vorlagenart")
    obj=Template.objects.create(organization=org,kind=kind,author=owner,
        subject="Fiktive Vorlage",markdown="Fiktiver Originalwortlaut",version=7)
    empty=Template.objects.create(organization=org,kind=kind,author=owner,
        subject="Fiktive leere Vorlage",markdown="Fiktiver leerer Text",version=1)
    for target in (obj,empty):
        AccessGrant.objects.create(organization=org,membership=reader_ctx,resource_kind="template",
            resource_id=target.pk,actions=["read"],reason="Fiktive Leseberechtigung")
    assert template_access(owner_ctx,"export",obj) and not template_access(reader_ctx,"export",obj)
    committee=RegistryRecord.objects.create(organization=org,kind="committee",name="Fiktiver Rat")
    attachments=[]
    for j,(checked,public,removed) in enumerate(((True,False,False),(False,True,False),(False,False,True)),1):
        content=f"Fiktiver Dateiinhalt {i}/{j}\n".encode()
        digest=hashlib.sha256(content).hexdigest()
        row=Attachment(template=obj,name="Gleicher Plan & Anlage.txt",digest=digest,size=len(content),
            media_type="text/plain",checked=checked,public=public,removed_at=timezone.now() if removed else None)
        row.file.save(f"synthetic-{uuid4()}.txt",ContentFile(content),save=True)
        attachments.append({"download":reverse("attachment_download",args=[row.pk]),
            "change":reverse("attachment_change",args=[row.pk]),"digest":digest,"checked":checked,"public":public,"removed":removed})
    rows=[
        Consultation.objects.create(template=obj,committee=committee,position=5,deciding=True,public=False,may_amend=True,amendment=long_text),
        Consultation.objects.create(template=obj,committee=committee,position=2,deciding=False,public=True,may_amend=False),
        Consultation.objects.create(template=obj,committee=committee,position=5,deciding=False,public=True,may_amend=True),
    ]
    rows=sorted(rows,key=lambda x:(x.position,str(x.pk)))
    archive(obj,owner,"Fiktive Archivfassung")
    def credentials(context):
        client=Client()
        client.force_login(context.user)
        session=client.session
        session["context_id"]=str(context.pk)
        session.save()
        return {"cookieName":settings.SESSION_COOKIE_NAME,"cookieValue":client.cookies[settings.SESSION_COOKIE_NAME].value}
    cases.append({"primary":credentials(reader_ctx if i==1 else owner_ctx),"reader":credentials(reader_ctx),
        "editor":i!=1,"detail":reverse("template_detail",args=[obj.pk]),
        "empty":reverse("template_detail",args=[empty.pk]),"add":reverse("template_consultation",args=[obj.pk]),
        "attachments":attachments,
        "consultations":[{"position":x.position,"public":x.public,"deciding":x.deciding,"mayAmend":x.may_amend,
            "amendment":x.amendment,"url":reverse("consultation_amendment",args=[x.pk])} for x in rows]})
module=types.ModuleType("template_consultation_attachment_fixture_urls")
module.urlpatterns=urlpatterns+[
    path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")}),
]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass
try:
    with make_server("127.0.0.1",8782,get_wsgi_application(),handler_class=QuietHandler) as server:
        # Private child-process pipe, not printed by JS.
        print(json.dumps({"cases":cases}),flush=True)
        server.serve_forever()
finally:
    media.cleanup()
