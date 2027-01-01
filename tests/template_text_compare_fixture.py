"""Actual internal WSGI template text comparison; synthetic records only."""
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
from core.models import Template,TemplateKind,TemplateVersion,PublicRecord,AuditEvent,Membership,Organization,User
from core.templates_service import archive
import hashlib
settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
call_command("migrate",verbosity=0)
cases=[]
long="LangerFiktiverText"*180
variants=[
    ("Interne Notiz","Interne Notiz","--- Alter Entwurf","+++ Neuer Entwurf\n<Anlage>\n"+long,None,"public-change"),
    ("Alt intern","Neu intern","Gleicher öffentlicher Text","Gleicher öffentlicher Text",None,"internal-change"),
    ("Intern","Intern","","",None,"empty"),
    ("Intern","Intern","","Neu",None,"added"),
    ("Intern","Intern","Alt","",None,"removed"),
    ("Intern","Intern","Zeile\n","Zeile",None,"line-ending"),
    ("Intern","Intern","","Neu","missing","missing"),
    ("Intern","Intern","","","null","null"),
]
for i in range(3):
    org=Organization.objects.create(name=f"Fiktive Gemeinde {i}",kind="association")
    user=User.objects.create_user(username=f"synthetic-compare-{i}",email=f"compare-{i}@example.invalid")
    context=Membership.objects.create(organization=org,user=user,role="author")
    kind=TemplateKind.objects.create(organization=org,name="Fiktive Vorlagenart")
    documents=[]
    for n,(old_i,new_i,old_p,new_p,legacy,key) in enumerate(variants):
        obj=Template.objects.create(organization=org,kind=kind,author=user,subject=f"Fiktive Vorlage {i}-{n}",reference="AZ-FIKTIV",
            markdown=old_i,public_markdown=old_p,version=1)
        if legacy is None:
            older=archive(obj,user,"Fiktive Archivfassung")
        else:
            snapshot={"markdown":old_i,"subject":obj.subject,"reference":obj.reference}
            if legacy=="null":snapshot["public_markdown"]=None
            older=TemplateVersion.objects.create(template=obj,version=1,snapshot=snapshot,author=user,
                reason="Fiktive Altfassung",digest=hashlib.sha256(json.dumps(snapshot,sort_keys=True).encode()).hexdigest())
        obj.markdown,obj.public_markdown,obj.version=new_i,new_p,2
        obj.save(update_fields=["markdown","public_markdown","version"])
        documents.append({"key":key,"title":obj.subject,"digest":older.digest,
            "url":reverse("template_compare",args=[obj.pk,1]),"return":reverse("template_detail",args=[obj.pk])})
    client=Client()
    client.force_login(user)
    session=client.session
    session["context_id"]=str(context.pk)
    session.save()
    cases.append({"cookieName":settings.SESSION_COOKIE_NAME,"cookieValue":client.cookies[settings.SESSION_COOKIE_NAME].value,"documents":documents})
module=types.ModuleType("template_text_compare_fixture_urls")
module.urlpatterns=urlpatterns+[path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")})]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
application=get_wsgi_application()
def snapshot():
    return list(Template.objects.order_by("pk").values()),list(TemplateVersion.objects.order_by("pk").values()),PublicRecord.objects.count(),AuditEvent.objects.count()
before=snapshot()
def guarded_application(environ,start_response):
    response=application(environ,start_response)
    assert environ["REQUEST_METHOD"]!="POST", "unexpected compare mutation request"
    if environ["PATH_INFO"].startswith("/vorlagen/"):
        assert snapshot()==before, "unexpected template/archive/public/audit mutation"
    return response
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass
with make_server("127.0.0.1",8804,guarded_application,handler_class=QuietHandler) as server:
    print(json.dumps({"cases":cases,"long":long}),flush=True)
    server.serve_forever()
