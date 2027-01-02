"""Actual anonymous public calendar hints; synthetic released records on loaned loopback."""
import json, os, sys, types
from pathlib import Path
from uuid import uuid4
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo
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
from django.views.static import serve
from django.http import JsonResponse
from django.utils import timezone
from config.urls import urlpatterns
from core.models import PublicRecord,PortalConfiguration,AuditEvent
settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
call_command("migrate",verbosity=0)
a,b,foreign=uuid4(),uuid4(),uuid4()
PortalConfiguration.objects.create(organization_id=a, domains=["127.0.0.1"],organizations=[str(a),str(b)])
PortalConfiguration.objects.create(organization_id=foreign,domains=["fremd.example.invalid"],organizations=[str(foreign)])
for org,title in ((a,"Fiktive Gemeinde A"),(b,"Fiktive Gemeinde B"),(foreign,"Fremde Testgemeinde")):
    PublicRecord.objects.create(id=org,organization_id=org,kind="organization",title=title,body="")
today=timezone.localdate()
month=today.replace(day=1)
following=(month.replace(day=28)+timedelta(days=4)).replace(day=1)
previous=(month-timedelta(days=1)).replace(day=1)
def record(org,title,date,*,valid=True):
    start=datetime.combine(date,time(10),ZoneInfo("Europe/Berlin"))
    return PublicRecord.objects.create(id=uuid4(),organization_id=org,kind="meeting",title=title,body="Fiktiver öffentlicher Sitzungstext",
        metadata={"starts_at":start.isoformat() if valid else start.replace(tzinfo=None).isoformat(),
                  "ends_at":(start+timedelta(hours=1)).isoformat(),"location":"Fiktiver Saal"})
one=record(a,"Fiktive Sitzung A",month+timedelta(days=1))
two=record(b,"Fiktive Sitzung B",month+timedelta(days=2))
next_record=record(a,"Fiktive Folgesitzung A",following+timedelta(days=1))
hidden=record(foreign,"Fremde Testsitzung",month+timedelta(days=1))
legacy=record(a,"Altdatum ohne Zone",month+timedelta(days=1),valid=False)
removed=record(a,"Zurückgezogener Testtermin",month+timedelta(days=1))
removed_id=str(removed.pk);removed.delete()
def snapshot():
    return (list(PublicRecord.objects.order_by("pk").values()),list(PortalConfiguration.objects.order_by("pk").values()),AuditEvent.objects.count())
before=snapshot()
def state(request):return JsonResponse({"unchanged":snapshot()==before})
module=types.ModuleType("public_calendar_hints_fixture_urls")
module.urlpatterns=urlpatterns+[path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")}),path("__fixture__/state/",state)]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):pass
with make_server("127.0.0.1",8819,get_wsgi_application(),handler_class=QuietHandler) as server:
    print(json.dumps({"a":str(a),"b":str(b),"foreign":str(foreign),"month":month.isoformat()[:7],"next":following.isoformat()[:7],"previous":previous.isoformat()[:7],
        "one":str(one.pk),"two":str(two.pk),"nextRecord":str(next_record.pk),"foreignRecord":str(hidden.pk),"legacy":str(legacy.pk),"removed":removed_id}),flush=True)
    server.serve_forever()
