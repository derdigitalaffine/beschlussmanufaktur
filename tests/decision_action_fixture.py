"""Real internal decision action editor; synthetic records only."""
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
from django.utils import timezone
from config.urls import urlpatterns
from core.models import User,Membership,Decision,Vote,Meeting,Notification,AuditEvent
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
    # Construct with direct actual models, same native permission/snapshot contract.
    from core.models import Organization,RegistryRecord,AgendaItem,Mandate
    org=Organization.objects.create(name=f"Fiktive Gemeinde {i}",kind="municipality")
    clerk=User.objects.create_user(username=f"clerk-{i}",email=f"clerk-{i}@example.invalid")
    staff=User.objects.create_user(username=f"staff-{i}",email=f"staff-{i}@example.invalid")
    old=User.objects.create_user(username=f"old-{i}",email=f"old-{i}@example.invalid")
    viewer=User.objects.create_user(username=f"viewer-{i}",email=f"viewer-{i}@example.invalid")
    c=Membership.objects.create(organization=org,user=clerk,role="clerk")
    a=Membership.objects.create(organization=org,user=staff,role="author")
    Membership.objects.create(organization=org,user=staff,role="reviewer")
    Membership.objects.create(organization=org,user=old,role="author",revoked_at=timezone.now())
    m=Membership.objects.create(organization=org,user=viewer,role="member")
    committee=RegistryRecord.objects.create(organization=org,kind="committee",name="Fiktiver Rat")
    now=timezone.now()
    today=timezone.localdate()
    term=RegistryRecord.objects.create(organization=org,kind="term",name="Fiktive Periode",starts_on=today-timezone.timedelta(days=365),ends_on=today+timezone.timedelta(days=365))
    function=RegistryRecord.objects.create(organization=org,kind="function",name="Fiktives Mitglied")
    Mandate.objects.create(committee=committee,term=term,function=function,user=viewer,starts_on=term.starts_on,ends_on=term.ends_on)
    urls=[]
    for j,(leader,state) in enumerate([("internal","approved"),("internal","return_pending"),("protected","live")]):
        meeting=Meeting.objects.create(organization=org,committee=committee,title=f"Fiktive Sitzung {i}-{j}",
            starts_at=now,ends_at=now+timezone.timedelta(hours=1),location="Rathaus",chair=clerk,scribe=clerk,
            created_by=clerk,state=state,leading_server=leader,
            permission_snapshot={str(c.pk):["read","private","protocol"],str(m.pk):["read","private"]})
        item=AgendaItem.objects.create(meeting=meeting,title=f"Fiktiver TOP {i}-{j}",position=1,public=True,proposed_by=clerk)
        vote=Vote.objects.create(meeting=meeting,item=item,wording="Fiktiver Beschluss",mode="manual",state="confirmed",opened_version=meeting.version,result={"outcome":"accepted"})
        d=Decision.objects.create(vote=vote,wording="Fiktiver Beschluss",result=vote.result,chair_confirmation="Feststellung",confirmed_by=clerk,
            responsible=old,status="closed" if j==0 else "open",progress="Synthetischer Altstand")
        urls.append(dict(url=reverse("decision",args=[d.pk]),id=str(d.pk)))
    cases.append(dict(**session(clerk,c),viewer=session(viewer,m),staff=session(staff,a),staffEmail=staff.email,staffId=str(staff.pk),oldEmail=old.email,urls=urls))
def state(request):
    return JsonResponse(dict(rows=[dict(id=str(n.pk),version=n.version,responsible=str(n.responsible_id) if n.responsible_id else None,status=n.status,progress=n.progress,
        due=n.due_on.isoformat() if n.due_on else None,updates=list(n.updates.order_by("version").values_list("version","snapshot"))) for n in Decision.objects.all()]))
module=types.ModuleType("decision_action_fixture_urls")
module.urlpatterns=urlpatterns+[path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")}),path("__fixture__/state/",state)]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):pass
with make_server("127.0.0.1",8817,get_wsgi_application(),handler_class=QuietHandler) as server:
    print(json.dumps({"cases":cases}),flush=True)
    server.serve_forever()
