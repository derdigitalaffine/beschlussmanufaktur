"""Real internal role/invitation history, synthetic only; no invitations sent."""
import json
import os
import sys
import types
from pathlib import Path
from uuid import UUID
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
from django.utils.formats import date_format
from config.urls import urlpatterns
from core.models import Organization,User,Membership,Invitation,AuditEvent
settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
call_command("migrate",verbosity=0)
org=Organization.objects.create(name="Fiktive Gemeinde",kind="municipality")
other=Organization.objects.create(name="Andere Fiktive Gemeinde",kind="municipality")
def person(name,first="",last=""):
    return User.objects.create_user(username=name,email=f"{name}@example.invalid",first_name=first,last_name=last)
admin=person("history-admin")
context=Membership.objects.create(user=admin,organization=org,role="organization_admin")
client=Client()
client.force_login(admin)
session=client.session
session["context_id"]=str(context.pk)
session.save()
now=timezone.now().replace(microsecond=0)
p=person("history-rows",last="Übersicht")
rows=[]
for n in reversed(range(1,42)):
    rows.append(Membership(id=UUID(int=n),organization=org,user=p,role="author",
        starts_at=now-timedelta(days=42-n//3),ends_at=now+timedelta(days=4,minutes=n),revoked_at=now-timedelta(hours=5)))
Membership.objects.bulk_create(rows)
Membership.objects.create(organization=other,user=p,role="author")
names=[]
for name,first,last,label in [("synthetic-first","Nurvorname","","Nurvorname"),("synthetic-last","","Nurnachname","Nurnachname"),("synthetic-blank"," "," ","synthetic-blank@example.invalid")]:
    user=person(name,first,last)
    role=Membership.objects.create(organization=org,user=user,role="author")
    names.append(dict(email=user.email,label=label,edit=reverse("edit_membership",args=[role.pk])))
rows.sort(key=lambda r:(r.starts_at,r.pk))
def stamp(value):
    return date_format(timezone.localtime(value),"c")
expected=[dict(start=stamp(r.starts_at),end=stamp(r.ends_at),revoked=stamp(r.revoked_at)) for r in rows]
records=[]
for n in range(1,26):
    records.append(Invitation(id=UUID(int=1000+n),organization=org,email=f"invitation-{n:02}@example.invalid",
        role="member",invited_by=admin,token_digest=f"{n:064x}",expires_at=now+timedelta(days=3)))
records[-1].accepted_at=now-timedelta(hours=4)
records[-2].revoked_at=now-timedelta(hours=3)
records[-3].expires_at=now-timedelta(hours=2)
Invitation.objects.bulk_create(records)
Invitation.objects.filter(organization=org).update(created_at=now-timedelta(days=1))
Invitation.objects.create(organization=other,email="foreign-history@example.invalid",role="member",
    invited_by=admin,token_digest="f"*64,expires_at=now+timedelta(days=3))
invitations=[dict(email=r.email,expires=stamp(r.expires_at),status=stamp(r.accepted_at or r.revoked_at) if r.accepted_at or r.revoked_at else None) for r in reversed(records[-20:])]
module=types.ModuleType("users_history_fixture_urls")
module.urlpatterns=urlpatterns+[path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")})]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
application=get_wsgi_application()
def snapshot():
    return (list(Membership.objects.order_by("pk").values()),list(Invitation.objects.order_by("pk").values()),AuditEvent.objects.count())
before=snapshot()
def guarded_application(environ,start_response):
    response=application(environ,start_response)
    assert environ["REQUEST_METHOD"]=="GET", "unexpected write request"
    if environ["PATH_INFO"]==reverse("users"):
        assert snapshot()==before, "unexpected membership/invitation/audit mutation"
    return response
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass
with make_server("127.0.0.1",8809,guarded_application,handler_class=QuietHandler) as server:
    print(json.dumps(dict(url=reverse("users"),query=p.email,expected=expected,names=names,invitations=invitations,
        cookieName=settings.SESSION_COOKIE_NAME,cookieValue=client.cookies[settings.SESSION_COOKIE_NAME].value)),flush=True)
    server.serve_forever()
