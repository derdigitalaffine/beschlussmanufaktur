"""Real loopback public Django portal/calendar fixture; synthetic hosts only."""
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
from django.urls import path
from django.views.static import serve
from config.urls import urlpatterns
from core.models import PortalConfiguration,PublicRecord

settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
settings.TIME_ZONE="Europe/Berlin"
call_command("migrate",verbosity=0)
a,b,c=uuid4(),uuid4(),uuid4()
# Synthetic stored host mappings; no actual DNS, portal config or publication.
PortalConfiguration.objects.create(organization_id=a,domains=["127.0.0.1"],
    organizations=[str(a),str(b)],title="Fiktives öffentliches Portal A")
PortalConfiguration.objects.create(organization_id=c,domains=["localhost"],
    organizations=[str(c)],title="Fiktives öffentliches Portal C")
for org,title in ((a,"Fiktiver Rat A"),(b,"Fiktiver Rat B"),(c,"Fiktiver Rat C")):
    PublicRecord.objects.create(id=org,organization_id=org,kind="organization",title=title)
def meeting(title,start,end,org=a):
    record=PublicRecord.objects.create(id=uuid4(),organization_id=org,kind="meeting",title=title,
        body="Fiktiver öffentlicher Originaltext",metadata={"starts_at":start,"ends_at":end,"location":"Fiktiver Sitzungssaal"})
    return {"id":str(record.pk),"title":title}
rows={
    "first":meeting("Fiktiver Monatsanfang","2026-10-31T23:15:00Z","2026-11-01T00:15:00Z"),
    "last":meeting("Fiktives Monatsende","2026-11-30T22:30:00Z","2026-11-30T23:45:00Z"),
    "previous":meeting("Fiktiver Vormonat","2026-10-31T22:15:00Z","2026-10-31T22:45:00Z"),
    "next":meeting("Fiktiver Folgemonat","2026-11-30T23:15:00Z","2026-12-01T00:15:00Z"),
    "other":meeting("Fiktiver anderer Rat","2026-11-02T18:00:00Z","2026-11-02T19:00:00Z",b),
    "foreign":meeting("Fiktiver Fremdhost","2026-11-02T18:00:00Z","2026-11-02T19:00:00Z",c),
    "bad":meeting("Fiktiver unbrauchbarer Termin","2026-11-03T18:00:00Z","2026-11-03T17:00:00Z"),
    "newyear":meeting("Fiktiver Jahresanfang","2026-12-31T23:15:00Z","2027-01-01T00:15:00Z"),
    "leap":meeting("Fiktiver Schalttag","2028-02-29T22:50:00Z","2028-02-29T23:20:00Z"),
    "march":meeting("Fiktiver Märztermin","2028-02-29T23:30:00Z","2028-03-01T00:00:00Z"),
}
module=types.ModuleType("public_month_export_fixture_urls")
module.urlpatterns=urlpatterns+[
    path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")}),
]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass
with make_server("127.0.0.1",8781,get_wsgi_application(),handler_class=QuietHandler) as server:
    print(json.dumps({"a":str(a),"b":str(b),"c":str(c),"rows":rows}),flush=True)
    server.serve_forever()
