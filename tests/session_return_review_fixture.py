"""Isolated real WSGI for the existing controlled-return review UI; synthetic only.
All journals are deliberately stale relative to their meeting. No transfer or
acceptance is possible in the browser fixture.
"""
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
from django.views.static import serve
from django.http import JsonResponse
from core.models import Organization,User,Membership,RegistryRecord,Meeting,SessionReturn,AuditEvent
from django.utils import timezone
from config.urls import urlpatterns
settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
call_command("migrate",verbosity=0)
cases=[]
for i in range(3):
    org=Organization.objects.create(name=f"Fiktive Gemeinde {i}",kind="association")
    clerk=User.objects.create_user(username=f"synthetic-return-{i}",email=f"clerk-{i}@example.invalid")
    context=Membership.objects.create(organization=org,user=clerk,role="clerk")
    committee=RegistryRecord.objects.create(organization=org,kind="committee",name="Fiktiver Rat")
    meeting=Meeting.objects.create(organization=org,committee=committee,title=f"Beispielsitzung {i}",
        starts_at=timezone.now(),ends_at=timezone.now()+timezone.timedelta(hours=2),location="Rathaus",
        chair=clerk,scribe=clerk,created_by=clerk,leading_server="protected",version=9)
    journals=[]
    for version,state,reason in [(1,"pending",""),(2,"pending",""),(3,"accepted","Gespeicherter Beispielgrund")]:
        journal=SessionReturn.objects.create(meeting=meeting,state=state,base_version=version,
            bundle={"state":"finished","marker":f"Originaljournal {i}-{version}"},digest=str(version)*64,
            requested_by=clerk,context_id=context.pk,reason=reason,
            reviewed_by=clerk if state=="accepted" else None)
        journals.append(dict(id=str(journal.pk),version=version))
    client=Client()
    client.force_login(clerk)
    session=client.session
    session["context_id"]=str(context.pk)
    session.save()
    cases.append(dict(url=reverse("session_returns",args=[meeting.pk]),journals=journals,
        cookieName=settings.SESSION_COOKIE_NAME,cookieValue=client.cookies[settings.SESSION_COOKIE_NAME].value))
def snapshot():
    return (list(Meeting.objects.order_by("pk").values()),list(SessionReturn.objects.order_by("pk").values()),list(AuditEvent.objects.order_by("pk").values()))
before=snapshot()
def unchanged(request):
    return JsonResponse({"unchanged":snapshot()==before})
module=types.ModuleType("session_return_review_fixture_urls")
module.urlpatterns=urlpatterns+[path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")}),path("__fixture__/unchanged/",unchanged)]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass
with make_server("127.0.0.1",8806,get_wsgi_application(),handler_class=QuietHandler) as server:
    print(json.dumps({"cases":cases}),flush=True)
    server.serve_forever()
