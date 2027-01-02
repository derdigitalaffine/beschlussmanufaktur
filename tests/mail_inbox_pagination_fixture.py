"""Real internal inbox review WSGI; local synthetic receipt rows, no mail I/O."""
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
from core.models import Organization,User,Membership,MailReceipt,AuditEvent
settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
call_command("migrate",verbosity=0)
cases=[]
allowed={}
for i in range(3):
    org=Organization.objects.create(name=f"Fiktive Gemeinde {i}",kind="association")
    actor=User.objects.create_user(username=f"synthetic-inbox-{i}",email=f"inbox-{i}@example.invalid")
    context=Membership.objects.create(organization=org,user=actor,role="organization_admin")
    own=MailReceipt.objects.bulk_create([MailReceipt(organization=org,mailbox=f"fixture-{i}",uidvalidity=1,uid=n,
        category="fixture",subject=f"Fiktive Nachricht {i}-{n:02}",preview=f"Fiktiver Inhalt {i}-{n:02}") for n in range(1,46)])
    ids=[r.pk for r in own]
    now=timezone.now()-timedelta(days=1)
    MailReceipt.objects.filter(pk__in=ids).update(received_at=now)
    MailReceipt.objects.filter(pk__in=ids[:5]).update(received_at=now+timedelta(hours=1))
    by_id={r.pk:r for r in own}
    rows=[dict(id=str(n),subject=by_id[n].subject,preview=by_id[n].preview) for n in sorted(ids[:5],reverse=True)+sorted(ids[5:],reverse=True)]
    allowed.update({str(n):actor.pk for n in ids})
    client=Client()
    client.force_login(actor)
    session=client.session
    session["context_id"]=str(context.pk)
    session.save()
    cases.append(dict(rows=rows,cookieName=settings.SESSION_COOKIE_NAME,cookieValue=client.cookies[settings.SESSION_COOKIE_NAME].value))
other=Organization.objects.create(name="Fiktive andere Gemeinde",kind="association")
foreign=MailReceipt.objects.create(organization=other,mailbox="fixture-foreign",uidvalidity=1,uid=1,
    category="fixture",subject="Fremde Testnachricht",preview="Fiktiver fremder Inhalt")
def immutable():
    fields=[f.attname for f in MailReceipt._meta.concrete_fields if f.name not in ("reviewed_at","reviewed_by")]
    return list(MailReceipt.objects.order_by("pk").values(*fields))
before=immutable()
def reviewed(request):
    receipts=list(MailReceipt.objects.filter(reviewed_at__isnull=False).order_by("pk"))
    ids=[str(r.pk) for r in receipts]
    audit=list(AuditEvent.objects.filter(action="mail.reviewed").order_by("pk"))
    good=(immutable()==before and all(allowed.get(str(r.pk))==r.reviewed_by_id for r in receipts)
          and sorted(str(a.object_id) for a in audit)==sorted(ids)
          and all(allowed.get(str(a.object_id))==a.actor_id for a in audit))
    return JsonResponse(dict(unchanged=good,ids=ids,audits=len(audit)))
module=types.ModuleType("mail_inbox_pagination_fixture_urls")
module.urlpatterns=urlpatterns+[path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")}),path("__fixture__/reviewed/",reviewed)]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass
with make_server("127.0.0.1",8812,get_wsgi_application(),handler_class=QuietHandler) as server:
    print(json.dumps(dict(url=reverse("mail_inbox"),cases=cases)),flush=True)
    server.serve_forever()
