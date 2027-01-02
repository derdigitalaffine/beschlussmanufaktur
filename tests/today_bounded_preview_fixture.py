"""Real internal dashboard WSGI, bounded Decision object retention on synthetic data."""
import json
import os
import sys
import types
from pathlib import Path
from uuid import UUID
from datetime import timedelta,date
from weakref import ref
import gc
from contextlib import nullcontext
from unittest.mock import patch
from urllib.parse import parse_qs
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
from django.db.models.signals import post_init
from config.urls import urlpatterns
from core.models import Organization,User,Membership,RegistryRecord,Meeting,AgendaItem,Vote,Decision,AuditEvent
settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
call_command("migrate",verbosity=0)
cases=[]
today=timezone.localdate()
for i,n in enumerate([0,1,8,500]):
    org=Organization.objects.create(name=f"Fiktive Gemeinde {i}",kind="association")
    clerk=User.objects.create_user(username=f"synthetic-today-{i}",email=f"clerk-{i}@example.invalid")
    chair=User.objects.create_user(username=f"synthetic-chair-{i}",email=f"chair-{i}@example.invalid")
    context=Membership.objects.create(organization=org,user=clerk,role="clerk")
    Membership.objects.create(organization=org,user=chair,role="chair")
    committee=RegistryRecord.objects.create(organization=org,kind="committee",name="Fiktiver Rat")
    meeting=Meeting.objects.create(organization=org,committee=committee,title=f"Fiktive Sitzung {i}",starts_at=timezone.now()+timedelta(days=2),
        ends_at=timezone.now()+timedelta(days=2,hours=1),location="Rathaus",chair=chair,scribe=clerk,created_by=clerk,statutory_count=13)
    def task(number,title,offset,status="open",responsible=clerk,meeting=meeting):
        item=AgendaItem.objects.create(meeting=meeting,position=number,title=title,proposed_by=clerk)
        vote=Vote.objects.create(meeting=meeting,item=item,wording="Fiktiver Beschluss",mode="manual",state="confirmed",
            opened_version=meeting.version,result={"outcome":"accepted"})
        obj=Decision.objects.create(id=UUID(int=i*1000+number),vote=vote,wording="Fiktiver Beschluss",chair_confirmation="Synthetische Feststellung",
            confirmed_by=clerk,responsible=responsible,due_on=None if offset is None else today+timedelta(days=offset),status=status)
        return obj
    offsets=(None,-5,0,-2,4,-5,0)
    rows=[task(j,f"Fiktive Aufgabe {i}-{j:03}",offsets[j%len(offsets)],["open","in_progress","reported"][j%3]) for j in reversed(range(1,n+1))]
    task(501,f"Ausgeschlossen abgeschlossen {i}",-30,"closed")
    task(502,f"Ausgeschlossen nicht erforderlich {i}",-31,"not_required")
    task(503,f"Ausgeschlossen andere Person {i}",-32,responsible=chair)
    foreign=Organization.objects.create(name=f"Fremde Körperschaft {i}",kind="association")
    body=RegistryRecord.objects.create(organization=foreign,kind="committee",name="Fremdrat")
    foreign_meeting=Meeting.objects.create(organization=foreign,committee=body,title="Fremdsitzung",starts_at=meeting.starts_at,ends_at=meeting.ends_at,
        chair=chair,scribe=clerk,created_by=clerk,statutory_count=13)
    task(504,f"Ausgeschlossen andere Körperschaft {i}",-33,meeting=foreign_meeting)
    rows.sort(key=lambda x:(not bool(x.due_on and x.due_on<today),x.due_on is None,x.due_on or date.max,str(x.pk)))
    expected=[dict(title=x.vote.item.title,url=reverse("decision",args=[x.pk]),
        due=x.due_on.strftime("%d.%m.%Y") if x.due_on else None,overdue=bool(x.due_on and x.due_on<today)) for x in rows[:4]]
    client=Client()
    client.force_login(clerk)
    session=client.session
    session["context_id"]=str(context.pk)
    session.save()
    cases.append(dict(total=n,rows=expected,meeting=meeting.title,cookieName=settings.SESSION_COOKIE_NAME,cookieValue=client.cookies[settings.SESSION_COOKIE_NAME].value))
module=types.ModuleType("today_bounded_preview_fixture_urls")
module.urlpatterns=urlpatterns+[path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")})]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
application=get_wsgi_application()
def snapshot():
    return (list(Decision.objects.order_by("pk").values()),list(Meeting.objects.order_by("pk").values()),AuditEvent.objects.count())
before=snapshot()
def guarded_application(environ,start_response):
    assert environ["REQUEST_METHOD"]=="GET", "unexpected write request"
    if environ["PATH_INFO"]!="/":
        return application(environ,start_response)
    mode=parse_qs(environ.get('QUERY_STRING','')).get('fixture_mode',['raw'])[0]
    assert mode in ('raw','checkpoint','fullsort')
    metadata=[]
    live={}
    count=0
    peak=0
    checkpoint_peak=0
    checkpoints=0
    def track(sender,instance,**kwargs):
        nonlocal count,peak,checkpoint_peak,checkpoints
        count+=1
        key=id(instance)
        live[key]=ref(instance,lambda unused,key=key:live.pop(key,None))
        peak=max(peak,len(live))
        if mode!='raw' and count%50==0:
            # In fixture only, collect dead ORM relationship cycles. The
            # sorting algorithm's retained references cannot be collected.
            gc.collect()
            checkpoints+=1
            checkpoint_peak=max(checkpoint_peak,len(live))
    def capture_start(status,headers,exc_info=None):
        metadata.append((status,headers,exc_info))
    # Same exact queryset/iterator/ACL/renderer and sort key. In fullsort
    # diagnostic only, replace nsmallest by the equivalent original full
    # materialize/sort/slice algorithm. No product file or state is changed.
    fullsort=lambda n,iterable,key:sorted(iterable,key=key)[:n]
    substitute=patch("core.home_tasks.nsmallest",new=fullsort) if mode=="fullsort" else nullcontext()
    post_init.connect(track,sender=Decision,weak=False)
    try:
        with substitute:
            response=application(environ,capture_start)
            try:
                body=list(response)
            finally:
                if hasattr(response,"close"):response.close()
    finally:
        post_init.disconnect(track,sender=Decision)
    assert snapshot()==before, "unexpected decision/meeting/audit mutation"
    status,headers,exc_info=metadata[0]
    start_response(status,headers+[("X-Fixture-Decision-Objects",str(count)),("X-Fixture-Decision-Peak",str(peak)),("X-Fixture-Decision-Checkpoint-Peak",str(checkpoint_peak)),("X-Fixture-Decision-Checkpoints",str(checkpoints)),("X-Fixture-Mode",mode)],exc_info)
    return body
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass
with make_server("127.0.0.1",8814,guarded_application,handler_class=QuietHandler) as server:
    print(json.dumps({"cases":cases}),flush=True)
    server.serve_forever()
