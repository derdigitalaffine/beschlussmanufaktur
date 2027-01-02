"""Real anonymous public search, scoped synthetic public directory only."""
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
from django.urls import path,reverse
from django.utils import timezone
from django.views.static import serve
from config.urls import urlpatterns
from core.models import PublicRecord,PortalConfiguration,AuditEvent
settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
call_command("migrate",verbosity=0)
north,south,unnamed,foreign=(uuid4() for _ in range(4))
PortalConfiguration.objects.create(organization_id=north,domains=["127.0.0.1"],organizations=[str(north),str(south),str(unnamed)])
def record(org,kind,title,pk=None,**extra):
    return PublicRecord.objects.create(id=pk or uuid4(),organization_id=org,kind=kind,title=title,**extra)
record(north,"organization","Fiktive Gemeinde Nord",north)
record(south,"organization","Fiktive Gemeinde Süd & Tal",south)
record(foreign,"organization","Nicht sichtbar auf diesem Host",foreign)
cases=[]
for org,committee_label,org_title,title in [
    (north,"Bauausschuss","Fiktive Gemeinde Nord","Fiktive Sitzung Nord"),
    (south,"Bauausschuss","Fiktive Gemeinde Süd & Tal","Fiktive Sitzung Süd"),
    (unnamed,"Bauausschuss","","Fiktive Sitzung ohne Titelzuordnung"),
    (north,"Einziges Gremium","","Fiktive andere Sitzung")]:
    committee=record(org,"committee",committee_label)
    start=timezone.now()+timezone.timedelta(days=7+len(cases))
    meeting=record(org,"meeting",title,metadata={"committee_id":str(committee.pk),"starts_at":start.isoformat(),"ends_at":(start+timezone.timedelta(hours=1)).isoformat(),"location":"Fiktiver Saal"})
    cases.append(dict(id=str(committee.pk),label=committee_label+(" · "+org_title if org_title else ""),org=str(org),title=title,url=reverse("public_detail",args=[meeting.pk])))
hidden=record(foreign,"committee","Nicht sichtbares Gremium")
record(foreign,"meeting","Nicht sichtbare Sitzung",metadata={"committee_id":str(hidden.pk),"starts_at":start.isoformat()})
module=types.ModuleType("public_search_filter_fixture_urls")
module.urlpatterns=urlpatterns+[path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")})]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
application=get_wsgi_application()
def snapshot():
    return (list(PublicRecord.objects.order_by("pk").values()),list(PortalConfiguration.objects.order_by("pk").values()),AuditEvent.objects.count())
before=snapshot()
def guarded_application(environ,start_response):
    response=application(environ,start_response)
    assert environ["REQUEST_METHOD"]=="GET", "unexpected public mutation request"
    if environ["PATH_INFO"]=="/":
        assert snapshot()==before, "unexpected public data mutation"
    return response
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass
with make_server("127.0.0.1",8808,guarded_application,handler_class=QuietHandler) as server:
    print(json.dumps({"cases":cases,"foreign":str(foreign),"hidden":str(hidden.pk)}),flush=True)
    server.serve_forever()
