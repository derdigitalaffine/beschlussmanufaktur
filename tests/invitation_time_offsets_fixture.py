"""Real loopback invitation time label fixture; synthetic archive and no transport."""
import json, os, sys, types
from pathlib import Path
from datetime import UTC,date,datetime,timedelta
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
def session(user,context):
    client=Client()
    client.force_login(user)
    s=client.session;s["context_id"]=str(context.pk);s.save()
    return dict(cookieName=settings.SESSION_COOKIE_NAME,cookieValue=client.cookies[settings.SESSION_COOKIE_NAME].value)
year=timezone.now().year+1
def last_sunday(month):
    d=date(year,month,31)
    return d-timedelta(days=(d.weekday()+1)%7)
autumn,spring=last_sunday(10),last_sunday(3)
seasons=[
    (datetime(year,10,autumn.day,0,30,tzinfo=UTC),autumn.strftime("%d.%m.%Y")+", 02:30 Uhr (UTC+02:00) bis 02:30 Uhr (UTC+01:00)"),
    (datetime(year,3,spring.day,0,30,tzinfo=UTC),spring.strftime("%d.%m.%Y")+", 01:30 Uhr (UTC+01:00) bis 03:30 Uhr (UTC+02:00)"),
    (datetime(year,7,14,8,0,tzinfo=UTC),f"14.07.{year}, 10:00 bis 11:00 Uhr"),
]
for i in range(3):
    org=Organization.objects.create(name=f"Fiktive Gemeinde {i}",kind="municipality")
    clerk=User.objects.create_user(username=f"clerk-{i}",email=f"clerk-{i}@example.invalid")
    chair=User.objects.create_user(username=f"chair-{i}",email=f"chair-{i}@example.invalid",first_name="Fiktiver",last_name="Vorsitz")
    member=User.objects.create_user(username=f"member-{i}",email=f"member-{i}@example.invalid",first_name="Fiktives",last_name="Mitglied")
    c=Membership.objects.create(organization=org,user=clerk,role="clerk")
    Membership.objects.create(organization=org,user=chair,role="chair")
    m=Membership.objects.create(organization=org,user=member,role="member")
    committee=RegistryRecord.objects.create(organization=org,kind="committee",name="Fiktiver Rat")
    today=timezone.localdate()
    term=RegistryRecord.objects.create(organization=org,kind="term",name="Fiktive Periode",starts_on=today-timedelta(days=365),ends_on=today+timedelta(days=900))
    function=RegistryRecord.objects.create(organization=org,kind="function",name="Fiktive Mitgliedschaft")
    Mandate.objects.create(committee=committee,term=term,function=function,user=member,starts_on=term.starts_on,ends_on=term.ends_on)
    rows=[]
    for j,(start,label) in enumerate(seasons):
        end=start+timedelta(hours=1)
        meeting=Meeting.objects.create(organization=org,committee=committee,title=f"Fiktive Sitzung {i}-{j}",
            starts_at=start,ends_at=end,location="Fiktiver Saal",chair=chair,scribe=clerk,created_by=clerk,statutory_count=13)
        AgendaItem.objects.create(meeting=meeting,title="Fiktiver Beratungsgegenstand",position=1,public=True,proposed_by=clerk)
        invitation=issue(c,meeting.pk,meeting.version)
        assert InvitationDelivery.objects.filter(invitation=invitation,user=member).exists()
        rows.append(dict(preview=reverse("meeting_invite",args=[meeting.pk]),detail=reverse("meeting_detail",args=[meeting.pk]),
            label=label,meetingId=str(meeting.pk),start=start.strftime("%Y%m%dT%H%M%SZ"),end=end.strftime("%Y%m%dT%H%M%SZ"),
            links={fmt:reverse("meeting_invitation_download",args=[invitation.pk,fmt]) for fmt in ("anschreiben","pdf","ics")}))
    cases.append(dict(clerk=session(clerk,c),member=session(member,m),rows=rows))
def snapshot():
    return (list(Meeting.objects.order_by("pk").values()),list(MeetingInvitation.objects.order_by("pk").values()),list(InvitationDelivery.objects.order_by("pk").values()),AuditEvent.objects.count())
before=snapshot()
def state(request):return JsonResponse({"unchanged":snapshot()==before})
module=types.ModuleType("invitation_time_offsets_fixture_urls")
module.urlpatterns=urlpatterns+[path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")}),path("__fixture__/state/",state)]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):pass
with make_server("127.0.0.1",8821,get_wsgi_application(),handler_class=QuietHandler) as server:
    print(json.dumps({"cases":cases}),flush=True)
    server.serve_forever()
