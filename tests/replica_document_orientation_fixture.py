"""Real loopback protected-role WSGI, only synthetic replicated documents."""
import hashlib
import json
import os
import sys
import types
from pathlib import Path
from uuid import uuid4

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
from django.urls import NoReverseMatch,path,reverse
from django.utils import timezone
from django.views.static import serve
from config.urls import urlpatterns
from core.models import ExchangeState,ExternalDocument,Membership,Organization,ReplicaAsset,User
settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
call_command("migrate",verbosity=0)
ExchangeState.objects.create(channel="protected",revision=1,received_at=timezone.now())
cases=[]
body="\n\n".join(f"Fiktiver Absatz {i:03d}." for i in range(120))
for index,(count,edit,can_export) in enumerate(((4,False,True),(0,False,False),(2,True,True))):
    org=Organization.objects.create(name=f"Fiktive Gemeinde {index}",kind="municipality")
    user=User.objects.create_user(username=f"synthetic-detail-reader-{index}",email=f"reader-{index}@example.invalid")
    context=Membership.objects.create(organization=org,user=user,role="member")
    files=[]
    for i in range(count):
        content=f"Fiktive Datei {index}/{i}\n".encode()
        digest=hashlib.sha256(content).hexdigest()
        asset=ReplicaAsset.objects.create(id=uuid4(),digest=digest,data=content)
        files.append({"id":str(asset.pk),"name":f"Fiktive Anlage {i+1} & Unterlage.txt",
            "digest":digest,"size":len(content),"media_type":"text/plain"})
    actions=["read"]+(["edit"] if edit else [])+(["export"] if can_export else [])
    obj=ExternalDocument.objects.create(id=uuid4(),organization_id=context.organization_id,
        title="Fiktive umfangreiche Vorlage",number="" if edit else "2026/41",version=7,
        markdown=body,permissions={str(context.pk):actions},attachments=files)
    for file in files:
        file["url"]=reverse("replica_asset",args=[obj.pk,file["id"]])
    client=Client()
    client.force_login(user)
    session=client.session
    session["context_id"]=str(context.pk)
    session.save()
    cases.append({"cookieName":settings.SESSION_COOKIE_NAME,"cookieValue":client.cookies[settings.SESSION_COOKIE_NAME].value,
        "edit":edit,"export":can_export,"detail":reverse("replica_document",args=[obj.pk]),"list":reverse("replica_documents"),
        "files":files,"number":obj.number,"pdf":reverse("replica_export",args=[obj.pk,"pdf"]),
        "docx":reverse("replica_export",args=[obj.pk,"docx"]),
        "proposal":reverse("replica_propose",args=[obj.pk]),"id":str(obj.pk)})
module=types.ModuleType("replica_document_orientation_fixture_urls")
module.urlpatterns=urlpatterns+[
    path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")}),
]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
# Independent existing downstream form is #314, not the detail change #401.
# Diagnose the known real route failure without pretending #401 repairs it.
case=cases[2]
diagnostic=Client(raise_request_exception=False)
diagnostic.cookies[case["cookieName"]]=case["cookieValue"]
response=diagnostic.get(case["proposal"])
proposal_ok=response.status_code==200
if not proposal_ok:
    exc=response.exc_info[1] if response.exc_info else None
    if response.status_code!=500 or not isinstance(exc,NoReverseMatch) or "registry" not in str(exc):
        raise AssertionError("Unexpected protected proposal GET result") from exc
    print("Protected proposal downstream #314: existing HTTP 500, NoReverseMatch registry; not accepted as a passing proposal GET.",file=sys.stderr,flush=True)
cases[2]["proposalOk"]=proposal_ok
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass
with make_server("127.0.0.1",8786,get_wsgi_application(),handler_class=QuietHandler) as server:
    # Private child-process pipe, not printed by JS.
    print(json.dumps({"cases":cases,"body":body}),flush=True)
    server.serve_forever()
