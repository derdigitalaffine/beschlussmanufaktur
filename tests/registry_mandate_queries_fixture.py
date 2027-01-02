"""Real internal registry WSGI mandate query acceptance, synthetic records only."""
import json
import os
import sys
import types
from pathlib import Path
from datetime import date
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"backend"))
os.environ["DJANGO_SETTINGS_MODULE"]="config.test_settings"
os.environ["SERVER_ROLE"]="internal"
import django
django.setup()
from django.conf import settings
from django.core.management import call_command
from django.core.wsgi import get_wsgi_application
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import path,reverse
from django.views.static import serve
from config.urls import urlpatterns
from core.models import Organization,User,Membership,RegistryRecord,Mandate,AuditEvent
settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
call_command("migrate",verbosity=0)
cases=[]
for i,n in enumerate([0,1,8,24]):
    org=Organization.objects.create(name=f"Fiktive Gemeinde {i}",kind="municipality")
    user=User.objects.create_user(username=f"synthetic-registry-{i}",email=f"admin-{i}@example.invalid")
    context=Membership.objects.create(user=user,organization=org,role="organization_admin")
    start,end=date(2024,1,1),date(2029,12,31)
    def record(kind,name,**kwargs):
        return RegistryRecord.objects.create(organization=org,kind=kind,name=name,**kwargs)
    committee=record("committee",f"Fiktiver Rat {i}")
    term=record("term","Testperiode",starts_on=start,ends_on=end)
    function=record("function","Testfunktion")
    def mandate(name,replaces=None):
        person=record("person",name)
        obj=Mandate(committee=committee,term=term,function=function,person=person,starts_on=start,ends_on=end,substitutes_for=replaces)
        obj.full_clean();obj.save()
        return obj
    principal=mandate(f"Reguläres Mandat {i}")
    rows=[dict(name=principal.person.name,url=reverse("registry_edit",args=["mandate",principal.pk]),badge=False)]
    for j in range(1,n+1):
        obj=mandate(f"Vertretende Testperson {i}-{j:02}",principal)
        rows.append(dict(name=obj.person.name,url=reverse("registry_edit",args=["mandate",obj.pk]),badge=True))
    client=Client()
    client.force_login(user)
    session=client.session
    session["context_id"]=str(context.pk)
    session.save()
    cases.append(dict(rows=rows,committee=committee.name,cookieName=settings.SESSION_COOKIE_NAME,
        cookieValue=client.cookies[settings.SESSION_COOKIE_NAME].value))
module=types.ModuleType("registry_mandate_queries_fixture_urls")
module.urlpatterns=urlpatterns+[path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")})]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
application=get_wsgi_application()
def snapshot():
    return (list(Mandate.objects.order_by("pk").values()),list(RegistryRecord.objects.order_by("pk").values()),AuditEvent.objects.count())
before=snapshot()
def guarded_application(environ,start_response):
    assert environ["REQUEST_METHOD"]=="GET", "unexpected write request"
    if environ["PATH_INFO"]!=reverse("registry"):
        return application(environ,start_response)
    metadata=[]
    def capture_start(status,headers,exc_info=None):
        metadata.append((status,headers,exc_info))
    with CaptureQueriesContext(connection) as captured:
        response=application(environ,capture_start)
        try:
            body=list(response)
        finally:
            if hasattr(response,"close"):response.close()
    count=sum('FROM "core_mandate"' in q["sql"] for q in captured.captured_queries)
    assert count==1, f"Registry rendered with {count} mandate queries, expected exactly one"
    assert snapshot()==before, "unexpected mandate/registry/audit mutation"
    status,headers,exc_info=metadata[0]
    start_response(status,headers+[("X-Fixture-Mandate-Queries",str(count))],exc_info)
    return body
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass
with make_server("127.0.0.1",8811,guarded_application,handler_class=QuietHandler) as server:
    print(json.dumps(dict(url=reverse("registry"),cases=cases)),flush=True)
    server.serve_forever()
