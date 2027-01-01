"""Actual protected-role WSGI document search; synthetic records only."""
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
from django.urls import path,reverse
from django.utils import timezone
from django.views.static import serve
from config.urls import urlpatterns
from core.models import ExchangeState,ExternalDocument,Membership,Organization,User
settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
call_command("migrate",verbosity=0)
ExchangeState.objects.create(channel="protected",revision=1,received_at=timezone.now())
cases=[]
long_title="A"*100+"B"+"C"*99
for i in range(4):
    org=Organization.objects.create(name=f"Fiktive Gemeinde {i}",kind="municipality")
    user=User.objects.create_user(username=f"synthetic-search-{i}",email=f"reader-{i}@example.invalid")
    context=Membership.objects.create(organization=org,user=user,role="member")
    documents=[]
    def add(title,number,version,read=True):
        obj=ExternalDocument.objects.create(id=uuid4(),organization_id=org.pk,title=title,number=number,version=version,
            markdown="Fiktiver Originaltext "+title+"\n\nLetzter Originalabsatz.",permissions={str(context.pk):["read"]} if read else {})
        return {"title":title,"number":number,"version":version,"url":reverse("replica_document",args=[obj.pk]),
                "body":obj.markdown}
    if i<3:
        documents=[add("Schulweg","2026/41",7),add("Schulweg 2026/41","2026/41",8),
            add("Sitzungsort <Tal> & + %_","AZ-9",2),add("Protokoll ohne Nummer","",4),
            add(long_title,"LANG-1",1),add("Gleicher Titel","2026/91",3),add("Gleicher Titel","2026/92",3),
            add("Gleicher Titel","2026/92",4)]
    hidden=add("Nicht bereitgestellte Mustervorlage","2026/41",9,False)
    client=Client()
    client.force_login(user)
    session=client.session
    session["context_id"]=str(context.pk)
    session.save()
    cases.append({"cookieName":settings.SESSION_COOKIE_NAME,"cookieValue":client.cookies[settings.SESSION_COOKIE_NAME].value,
        "documents":documents,"hidden":hidden,"org":org.name})
module=types.ModuleType("replica_document_search_fixture_urls")
module.urlpatterns=urlpatterns+[path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")})]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass
with make_server("127.0.0.1",8792,get_wsgi_application(),handler_class=QuietHandler) as server:
    print(json.dumps({"cases":cases,"url":reverse("replica_documents"),"longTitle":long_title}),flush=True)
    server.serve_forever()
