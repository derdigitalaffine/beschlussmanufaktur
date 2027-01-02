"""Real personal invitation PDF exports, with frozen synthetic sender names."""
import json, os, sys, types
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
from core.models import Organization,User,Membership,RegistryRecord,Mandate,Meeting,AgendaItem,MeetingInvitation,InvitationDelivery,AuditEvent
from core.meetings_service import issue
settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
call_command("migrate",verbosity=0)
cases=[]
for i in range(3):
    rows=[]
    for j,sender in enumerate(("Musterverband","W"*200,("Musterverwaltung Gemeindeverbund "*7)[:200].rstrip())):
        org=Organization.objects.create(name=sender,kind="municipality")
        clerk=User.objects.create_user(username=f"clerk-{i}-{j}",email=f"clerk-{i}-{j}@example.invalid")
        chair=User.objects.create_user(username=f"chair-{i}-{j}",email=f"chair-{i}-{j}@example.invalid",first_name="Mara",last_name="Muster")
        member=User.objects.create_user(username=f"member-{i}-{j}",email=f"member-{i}-{j}@example.invalid",first_name="Fiktives",last_name="Mitglied")
        c=Membership.objects.create(organization=org,user=clerk,role="clerk")
        Membership.objects.create(organization=org,user=chair,role="chair")
        m=Membership.objects.create(organization=org,user=member,role="member")
        committee=RegistryRecord.objects.create(organization=org,kind="committee",name="Fiktiver Rat")
        today=timezone.localdate()
        term=RegistryRecord.objects.create(organization=org,kind="term",name="Fiktive Periode",starts_on=today-timedelta(days=365),ends_on=today+timedelta(days=365))
        function=RegistryRecord.objects.create(organization=org,kind="function",name="Fiktive Mitgliedschaft")
        Mandate.objects.create(committee=committee,term=term,function=function,user=member,starts_on=term.starts_on,ends_on=term.ends_on)
        start=timezone.now()+timedelta(days=30)
        meeting=Meeting.objects.create(organization=org,committee=committee,title=f"Fiktive Sitzung {i}-{j}",starts_at=start,ends_at=start+timedelta(hours=1),
            location="Fiktiver Saal",chair=chair,scribe=clerk,created_by=clerk,statutory_count=13)
        AgendaItem.objects.create(meeting=meeting,title="Fiktiver Beratungsgegenstand",position=1,public=True,proposed_by=clerk)
        invitation=issue(c,meeting.pk,meeting.version)
        delivery=InvitationDelivery.objects.get(invitation=invitation,user=member)
        assert invitation.snapshot["organization"]==sender==delivery.snapshot["organization"]
        org.name=f"Umbenannte fiktive Gemeinde {i}-{j}";org.save(update_fields=["name"])
        client=Client();client.force_login(member)
        session=client.session;session["context_id"]=str(m.pk);session.save()
        rows.append(dict(sender=sender,cookieName=settings.SESSION_COOKIE_NAME,cookieValue=client.cookies[settings.SESSION_COOKIE_NAME].value,
            detail=reverse("meeting_detail",args=[meeting.pk]),meetingId=str(meeting.pk),
            links={fmt:reverse("meeting_invitation_download",args=[invitation.pk,fmt]) for fmt in ("anschreiben","pdf")}))
    cases.append(rows)
def snapshot():
    return (list(Organization.objects.order_by("pk").values()),list(Meeting.objects.order_by("pk").values()),
        list(MeetingInvitation.objects.order_by("pk").values()),list(InvitationDelivery.objects.order_by("pk").values()),AuditEvent.objects.count())
before=snapshot()
def state(request):return JsonResponse({"unchanged":snapshot()==before})
module=types.ModuleType("letter_sender_fixture_urls")
module.urlpatterns=urlpatterns+[path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")}),path("__fixture__/state/",state)]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):pass
with make_server("127.0.0.1",8823,get_wsgi_application(),handler_class=QuietHandler) as server:
    print(json.dumps({"cases":cases}),flush=True)
    server.serve_forever()
