"""Real internal/protected personal-note conflict editor; synthetic records only."""
import json
import os
import sys
import types
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"backend"))
role=sys.argv[1]
assert role in ("internal","protected")
os.environ["DJANGO_SETTINGS_MODULE"]="config.test_settings"
os.environ["SERVER_ROLE"]=role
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
from core.models import Organization,User,Membership,RegistryRecord,Meeting,PersonalNote,ExchangeState,AuditEvent
settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
call_command("migrate",verbosity=0)
if role=="protected":
    ExchangeState.objects.create(channel="protected",revision=1,received_at=timezone.now())
cases=[]
for i in range(3):
    org=Organization.objects.create(name=f"Fiktive Gemeinde {i}",kind="municipality")
    user=User.objects.create_user(username=f"synthetic-note-{i}",email=f"note-{i}@example.invalid")
    context=Membership.objects.create(organization=org,user=user,role="clerk")
    committee=RegistryRecord.objects.create(organization=org,kind="committee",name="Fiktiver Rat")
    now=timezone.now()
    meeting=Meeting.objects.create(organization=org,committee=committee,title=f"Fiktive Sitzung {i}",
        starts_at=now,ends_at=now+timezone.timedelta(hours=1),location="Rathaus",chair=user,scribe=user,
        created_by=user,state="approved",leading_server="internal",permission_snapshot={str(context.pk):["read","private"]})
    stored=PersonalNote.objects.create(owner=user,context=context,meeting=meeting,markdown=f"ALT {i}",version=1)
    client=Client()
    client.force_login(user)
    session=client.session
    session["context_id"]=str(context.pk)
    session.save()
    cases.append(dict(url=reverse("personal_note",args=[meeting.pk]),id=str(stored.pk),cookieName=settings.SESSION_COOKIE_NAME,
        cookieValue=client.cookies[settings.SESSION_COOKIE_NAME].value))
def unchanged():
    return (list(Meeting.objects.order_by("pk").values()),AuditEvent.objects.count(),
        list(PersonalNote.objects.order_by("pk").values("pk","owner_id","context_id","meeting_id")))
before=unchanged()
def state(request):
    return JsonResponse(dict(unchanged=unchanged()==before,notes=[dict(id=str(n.pk),version=n.version,text=n.markdown)
        for n in PersonalNote.objects.order_by("pk")]))
module=types.ModuleType(f"personal_note_conflict_fixture_{role}_urls")
module.urlpatterns=urlpatterns+[path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")}),path("__fixture__/state/",state)]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass
with make_server("127.0.0.1",8815 if role=="internal" else 8816,get_wsgi_application(),handler_class=QuietHandler) as server:
    print(json.dumps({"cases":cases}),flush=True)
    server.serve_forever()
