"""Real internal meeting list WSGI, synthetic mandate and meetings only."""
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
from django.utils import timezone
from config.urls import urlpatterns
from core.models import Organization,User,Membership,RegistryRecord,Mandate,Meeting
settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
call_command("migrate",verbosity=0)
org=Organization.objects.create(name="Fiktive Gemeinde",kind="association")
clerk=User.objects.create_user(username="synthetic-calendar-clerk",email="clerk@example.invalid")
chair=User.objects.create_user(username="synthetic-calendar-chair",email="chair@example.invalid")
member=User.objects.create_user(username="synthetic-calendar-member",email="member@example.invalid")
c=Membership.objects.create(organization=org,user=clerk,role="clerk")
h=Membership.objects.create(organization=org,user=chair,role="chair")
m=Membership.objects.create(organization=org,user=member,role="member")
committee=RegistryRecord.objects.create(organization=org,kind="committee",name="Fiktiver Rat")
term=RegistryRecord.objects.create(organization=org,kind="term",name="Periode",starts_on=timezone.localdate()-timedelta(days=365),ends_on=timezone.localdate()+timedelta(days=365))
function=RegistryRecord.objects.create(organization=org,kind="function",name="Ratsmitglied")
Mandate.objects.create(committee=committee,term=term,function=function,user=member,starts_on=term.starts_on,ends_on=term.ends_on)
now=timezone.now()
rows=Meeting.objects.bulk_create([Meeting(organization=org,committee=committee,chair=chair,scribe=clerk,created_by=clerk,state="finished",
    title=f"Bürger & Rat – Archiv {i:02}",location="Rathaus",starts_at=now-timedelta(days=1+i//3),
    ends_at=now-timedelta(days=1+i//3)+timedelta(hours=1)) for i in range(57)])
def meeting(title,start,state,organization=org,body=committee):
    return Meeting.objects.create(organization=organization,committee=body,chair=chair,scribe=clerk,created_by=clerk,
        state=state,title=title,location="Rathaus",starts_at=start,ends_at=start+timedelta(hours=1))
meeting("Bürger & Rat – noch nicht freigegebene Vorbereitung",now+timedelta(days=10),"preparation")
upcoming=meeting("Nächster Testtermin",now+timedelta(days=2),"invited")
other=Organization.objects.create(name="Fiktive fremde Körperschaft",kind="municipality")
other_committee=RegistryRecord.objects.create(organization=other,kind="committee",name="Fremdrat")
Membership.objects.create(organization=other,user=clerk,role="clerk")
Membership.objects.create(organization=other,user=chair,role="chair")
meeting("Bürger & Rat – Fremdtermin",now-timedelta(days=1),"finished",other,other_committee)
client=Client()
client.force_login(member)
session=client.session
session["context_id"]=str(m.pk)
session.save()
rows.sort(key=lambda x:(-x.starts_at.timestamp(),x.pk))
expected=[dict(title=x.title,url=reverse("meeting_detail",args=[x.pk])) for x in rows]
module=types.ModuleType("meeting_list_pagination_fixture_urls")
module.urlpatterns=urlpatterns+[path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")})]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
application=get_wsgi_application()
before=list(Meeting.objects.order_by("pk").values())
def guarded_application(environ,start_response):
    response=application(environ,start_response)
    assert environ["REQUEST_METHOD"]=="GET", "unexpected write request"
    if environ["PATH_INFO"].startswith("/sitzungen/"):
        assert list(Meeting.objects.order_by("pk").values())==before, "unexpected meeting mutation"
    return response
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass
with make_server("127.0.0.1",8810,guarded_application,handler_class=QuietHandler) as server:
    print(json.dumps(dict(url=reverse("meetings"),expected=expected,upcoming=reverse("meeting_detail",args=[upcoming.pk]),
      cookieName=settings.SESSION_COOKIE_NAME,cookieValue=client.cookies[settings.SESSION_COOKIE_NAME].value)),flush=True)
    server.serve_forever()
