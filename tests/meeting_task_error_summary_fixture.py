"""Real internal meeting task forms, synthetic invalid attempts only."""
import json
import os
import sys
import types
from pathlib import Path
from datetime import timedelta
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
from django.utils import timezone
from config.urls import urlpatterns
from core.models import Organization,User,Membership,RegistryRecord,Mandate,Meeting,AgendaItem,MeetingAmendment,AuditEvent
settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
call_command("migrate",verbosity=0)
cases=[]
for i in range(3):
    org=Organization.objects.create(name=f"Fiktive Gemeinde {i}",kind="association")
    clerk=User.objects.create_user(username=f"synthetic-form-clerk-{i}",email=f"clerk-{i}@example.invalid")
    chair=User.objects.create_user(username=f"synthetic-form-chair-{i}",email=f"chair-{i}@example.invalid")
    c=Membership.objects.create(organization=org,user=clerk,role="clerk")
    Membership.objects.create(organization=org,user=chair,role="chair")
    committee=RegistryRecord.objects.create(organization=org,kind="committee",name="Fiktiver Rat")
    now=timezone.now()
    def meeting(state):
        return Meeting.objects.create(organization=org,committee=committee,title=f"Fiktive Sitzung {i} {state}",
            chair=chair,scribe=clerk,created_by=clerk,state=state,starts_at=now+timedelta(days=10),
            ends_at=now+timedelta(days=10,hours=2),location="Rathaus",statutory_count=13)
    draft=meeting("preparation")
    invited=meeting("invited")
    client=Client()
    client.force_login(clerk)
    session=client.session
    session["context_id"]=str(c.pk)
    session.save()
    cases.append(dict(plan=reverse("meeting_new"),agenda=reverse("meeting_agenda_new",args=[draft.pk]),
        amendment=reverse("meeting_amendment",args=[invited.pk]),committee=str(committee.pk),clerk=str(clerk.pk),chair=str(chair.pk),
        cookieName=settings.SESSION_COOKIE_NAME,cookieValue=client.cookies[settings.SESSION_COOKIE_NAME].value))
def snapshot():
    return (list(Meeting.objects.order_by("pk").values()),list(AgendaItem.objects.order_by("pk").values()),
        list(MeetingAmendment.objects.order_by("pk").values()),list(AuditEvent.objects.order_by("pk").values()))
before=snapshot()
def unchanged(request):
    return JsonResponse({"unchanged":snapshot()==before})
module=types.ModuleType("meeting_task_error_summary_fixture_urls")
module.urlpatterns=urlpatterns+[path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")}),path("__fixture__/unchanged/",unchanged)]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass
with make_server("127.0.0.1",8813,get_wsgi_application(),handler_class=QuietHandler) as server:
    print(json.dumps({"cases":cases}),flush=True)
    server.serve_forever()
