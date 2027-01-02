"""Real internal agenda minute presentation on loopback; synthetic data only."""
import json, os, sys, types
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
from django.utils import timezone
from config.urls import urlpatterns
from core.models import Organization,User,Membership,RegistryRecord,Mandate,Meeting,AgendaItem,MeetingInvitation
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
for i in range(3):
    org=Organization.objects.create(name=f"Fiktive Gemeinde {i}",kind="municipality")
    clerk=User.objects.create_user(username=f"clerk-{i}",email=f"clerk-{i}@example.invalid")
    chair=User.objects.create_user(username=f"chair-{i}",email=f"chair-{i}@example.invalid")
    member=User.objects.create_user(username=f"member-{i}",email=f"member-{i}@example.invalid")
    c=Membership.objects.create(organization=org,user=clerk,role="clerk")
    Membership.objects.create(organization=org,user=chair,role="chair")
    m=Membership.objects.create(organization=org,user=member,role="member")
    committee=RegistryRecord.objects.create(organization=org,kind="committee",name="Fiktiver Rat")
    today=timezone.localdate()
    term=RegistryRecord.objects.create(organization=org,kind="term",name="Fiktive Periode",starts_on=today-timezone.timedelta(days=365),ends_on=today+timezone.timedelta(days=365))
    function=RegistryRecord.objects.create(organization=org,kind="function",name="Fiktive Mitgliedschaft")
    Mandate.objects.create(committee=committee,term=term,function=function,user=member,starts_on=term.starts_on,ends_on=term.ends_on)
    now=timezone.now()+timezone.timedelta(days=10)
    pages=[]
    for j in range(2):
        meeting=Meeting.objects.create(organization=org,committee=committee,title=f"Fiktive Sitzung {i}-{j}",
            starts_at=now,ends_at=now+timezone.timedelta(hours=2),location="Rathaus",chair=chair,scribe=clerk,created_by=clerk,statutory_count=13)
        rows=[]
        for n,(value,public,label) in enumerate([(None,True,"TOP 1 ÖS"),(0,False,"TOP 1 NÖS"),(5,True,"TOP 2 ÖS"),(120,False,"TOP 2 NÖS")]):
            title=f"Synthetischer Beratungsgegenstand {n}"
            item=AgendaItem.objects.create(meeting=meeting,title=title,position=n+1,public=public,proposed_by=clerk,public_title="" if public else "Fiktive nichtöffentliche Beratung",estimated_minutes=value,markdown="Fiktiver Sachverhalt")
            rows.append(dict(id=str(item.pk),url=reverse("meeting_agenda_read",args=[meeting.pk,item.pk]),title=title,value=value,label=label))
        if j:issue(c,meeting.pk,meeting.version)
        pages.append(dict(url=reverse("meeting_detail",args=[meeting.pk]),rows=rows))
    cases.append(dict(**session(clerk,c),member=session(member,m),pages=pages))
def data():
    return (list(Meeting.objects.order_by("pk").values()),list(AgendaItem.objects.order_by("pk").values()),list(MeetingInvitation.objects.order_by("pk").values()))
before=data()
def state(request):return JsonResponse({"unchanged":data()==before})
module=types.ModuleType("agenda_minutes_fixture_urls")
module.urlpatterns=urlpatterns+[path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")}),path("__fixture__/state/",state)]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):pass
with make_server("127.0.0.1",8818,get_wsgi_application(),handler_class=QuietHandler) as server:
    print(json.dumps({"cases":cases}),flush=True)
    server.serve_forever()
