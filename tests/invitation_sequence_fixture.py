"""Real loopback archived invitation-calendar revision acceptance; synthetic only."""
import json, os, sys, types, hashlib
from pathlib import Path
from datetime import UTC,timedelta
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
from django.utils.dateparse import parse_datetime
from config.urls import urlpatterns
from core.models import Organization,User,Membership,RegistryRecord,Mandate,Meeting,AgendaItem,MeetingInvitation,InvitationDelivery,MeetingAmendment,AuditEvent
from core.meetings_service import issue,approve_amendment
settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
call_command("migrate",verbosity=0)
cases=[]
def client_for(user,context):
    client=Client()
    client.force_login(user)
    s=client.session;s["context_id"]=str(context.pk);s.save()
    return client
def credentials(client):
    return dict(cookieName=settings.SESSION_COOKIE_NAME,cookieValue=client.cookies[settings.SESSION_COOKIE_NAME].value)
def utc(value):return parse_datetime(value).astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
title="Fiktive Ratssitzung, Teil 1; "+"Öffentliche Beratung "*5
location="Fiktiver Ratssaal, Südflügel; Tür 2"
for i in range(3):
    org=Organization.objects.create(name=f"Fiktive Gemeinde {i}",kind="municipality")
    clerk=User.objects.create_user(username=f"clerk-{i}",email=f"clerk-{i}@example.invalid")
    chair=User.objects.create_user(username=f"chair-{i}",email=f"chair-{i}@example.invalid")
    member=User.objects.create_user(username=f"member-{i}",email=f"member-{i}@example.invalid")
    c=Membership.objects.create(organization=org,user=clerk,role="clerk")
    h=Membership.objects.create(organization=org,user=chair,role="chair")
    m=Membership.objects.create(organization=org,user=member,role="member")
    committee=RegistryRecord.objects.create(organization=org,kind="committee",name="Fiktiver Rat")
    today=timezone.localdate()
    term=RegistryRecord.objects.create(organization=org,kind="term",name="Fiktive Periode",starts_on=today-timedelta(days=365),ends_on=today+timedelta(days=365))
    function=RegistryRecord.objects.create(organization=org,kind="function",name="Fiktive Mitgliedschaft")
    Mandate.objects.create(committee=committee,term=term,function=function,user=member,starts_on=term.starts_on,ends_on=term.ends_on)
    start=(timezone.now()+timedelta(days=30)).replace(microsecond=0)
    end=start+timedelta(hours=1)
    meeting=Meeting.objects.create(organization=org,committee=committee,title=title,starts_at=start,ends_at=end,
        location=location,chair=chair,scribe=clerk,created_by=clerk,statutory_count=13)
    AgendaItem.objects.create(meeting=meeting,title="Fiktiver Beratungsgegenstand",position=1,public=True,proposed_by=clerk)
    first=issue(c,meeting.pk,meeting.version)
    clerk_client=client_for(clerk,c)
    original=clerk_client.get(reverse("meeting_invitation_download",args=[first.pk,"ics"]),HTTP_HOST="127.0.0.1")
    assert original.status_code==200, original.status_code
    digest=hashlib.sha256(original.content).hexdigest()
    meeting.refresh_from_db()
    change=MeetingAmendment.objects.create(meeting=meeting,base_version=meeting.version,kind="reschedule",
        reason="Fiktiver genehmigter Terminwechsel",requested_by=clerk,
        data={"starts_at":(start+timedelta(days=2)).isoformat(),"ends_at":(end+timedelta(days=2)).isoformat()})
    approve_amendment(h,change.pk,"Fiktive Feststellung dokumentiert")
    meeting.refresh_from_db()
    second=issue(c,meeting.pk,meeting.version,"Fiktiver Terminwechsel")
    meeting.refresh_from_db()
    third=issue(c,meeting.pk,meeting.version,"Fiktiver erneuter Versandstand")
    rows=[]
    for inv in (first,second,third):
        assert InvitationDelivery.objects.filter(invitation=inv,user=member).exists()
        rows.append(dict(revision=inv.revision,url=reverse("meeting_invitation_download",args=[inv.pk,"ics"]),
            start=utc(inv.snapshot["starts_at"]),end=utc(inv.snapshot["ends_at"])))
    cases.append(dict(clerk=credentials(clerk_client),member=credentials(client_for(member,m)),rows=rows,
        oldDigest=digest,meetingId=str(meeting.pk),detail=reverse("meeting_detail",args=[meeting.pk]),title=title,location=location))
def snapshot():
    return (list(Meeting.objects.order_by("pk").values()),list(MeetingInvitation.objects.order_by("pk").values()),
        list(InvitationDelivery.objects.order_by("pk").values()),list(MeetingAmendment.objects.order_by("pk").values()),AuditEvent.objects.count())
before=snapshot()
def state(request):return JsonResponse({"unchanged":snapshot()==before})
module=types.ModuleType("invitation_sequence_fixture_urls")
module.urlpatterns=urlpatterns+[path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")}),path("__fixture__/state/",state)]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):pass
with make_server("127.0.0.1",8822,get_wsgi_application(),handler_class=QuietHandler) as server:
    print(json.dumps({"cases":cases}),flush=True)
    server.serve_forever()
