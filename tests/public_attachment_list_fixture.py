"""Actual public WSGI attachment list; synthetic records only."""
import json
import os
import sys
import types
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"backend"))
os.environ["DJANGO_SETTINGS_MODULE"]="config.test_settings"
os.environ["SERVER_ROLE"]="public"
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
from core.models import PublicRecord,ReplicaAsset,AuditEvent
import hashlib,io
from reportlab.pdfgen import canvas
settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
call_command("migrate",verbosity=0)
cases=[]
organization=uuid4()
for index,names in enumerate((["Lageplan.pdf","Lageplan.pdf","Übersicht-"+"L"*150+".pdf"],["Übersicht.pdf"],[])):
    attachments=[]
    for number,name in enumerate(names,1):
        output=io.BytesIO()
        pdf=canvas.Canvas(output,pagesize=(200,120),invariant=True)
        pdf.drawString(10,80,f"Fiktive Anlage {index}-{number}")
        pdf.showPage();pdf.save()
        payload=output.getvalue()
        obj=ReplicaAsset.objects.create(id=uuid4(),digest=hashlib.sha256(payload).hexdigest(),data=payload)
        attachments.append({"id":str(obj.pk),"name":name,"digest":obj.digest})
    record=PublicRecord.objects.create(id=uuid4(),organization_id=organization,kind="template",
        title=f"Fiktive veröffentlichte Vorlage {index}",body="Fiktiver öffentlicher Text",attachments=attachments)
    cases.append({"title":record.title,"url":reverse("public_detail",args=[record.pk]),
        "pdf":reverse("replica_export",args=[record.pk,"pdf"]),"docx":reverse("replica_export",args=[record.pk,"docx"]),
        "attachments":[{**a,"url":reverse("replica_asset",args=[record.pk,a["id"]])} for a in attachments]})
module=types.ModuleType("public_attachment_list_fixture_urls")
module.urlpatterns=urlpatterns+[path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")})]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
application=get_wsgi_application()
def snapshot():
    return list(PublicRecord.objects.order_by("pk").values()),list(ReplicaAsset.objects.order_by("pk").values()),AuditEvent.objects.count()
before=snapshot()
def guarded_application(environ,start_response):
    response=application(environ,start_response)
    assert environ["REQUEST_METHOD"]!="POST", "unexpected public mutation request"
    if environ["PATH_INFO"].startswith(("/informationen/","/dokumente/")):
        assert snapshot()==before, "unexpected public record/asset/audit mutation"
    return response
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass
with make_server("127.0.0.1",8805,guarded_application,handler_class=QuietHandler) as server:
    print(json.dumps({"cases":cases}),flush=True)
    server.serve_forever()
