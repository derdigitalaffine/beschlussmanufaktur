"""Actual internal WSGI grant worklist; synthetic records only."""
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
from django.utils import timezone
from django.views.static import serve
from config.urls import urlpatterns
from core.models import AccessGrant,AuditEvent,Membership,Organization,User
from unittest.mock import patch
from datetime import timedelta
settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
call_command("migrate",verbosity=0)
cases=[]
now=timezone.now()+timedelta(seconds=30)
for i in range(4):
    org=Organization.objects.create(name=f"Fiktive Gemeinde {i}",kind="association")
    admin=User.objects.create_user(username=f"synthetic-grant-admin-{i}",email=f"admin-{i}@example.invalid")
    user=User.objects.create_user(username=f"synthetic-grant-member-{i}",email=f"member-{i}@example.invalid")
    context=Membership.objects.create(organization=org,user=admin,role="organization_admin")
    member=Membership.objects.create(organization=org,user=user,role="member")
    expected=[]
    if i<3:
        for index,(end,revoked,status) in enumerate((
            (None,None,"Nicht entzogen"), (now+timedelta(days=1),None,"Nicht entzogen"),
            (now,None,"Abgelaufen"),(now-timedelta(days=1),None,"Abgelaufen"),
            (now+timedelta(days=1),now-timedelta(hours=1),"Entzogen"),
        )):
            obj=AccessGrant.objects.create(organization=org,membership=member,resource_kind="organization",
                resource_id=org.pk,actions=["read","review","export"],reason=f"Fiktive Zuweisung {i}-{index}",
                expires_at=end,revoked_at=revoked)
            with timezone.override("Europe/Berlin"):
                fmt=lambda t: timezone.localtime(t).strftime("%d.%m.%Y, %H:%M")+" Uhr" if t else None
                expected.append({"id":str(obj.pk),"status":status,"end":fmt(end),"revoked":fmt(revoked),
                    "reason":obj.reason,"url":reverse("revoke_grant",args=[obj.pk])})
    client=Client()
    client.force_login(admin)
    session=client.session
    session["context_id"]=str(context.pk)
    session.save()
    cases.append({"cookieName":settings.SESSION_COOKIE_NAME,"cookieValue":client.cookies[settings.SESSION_COOKIE_NAME].value,
        "grants":expected,"email":user.email,"resource":"Körperschaft / "+str(org.pk)})
module=types.ModuleType("grant_worklist_fixture_urls")
module.urlpatterns=urlpatterns+[path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")})]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
application=get_wsgi_application()
def snapshot():
    return list(AccessGrant.objects.order_by("pk").values()),AuditEvent.objects.count()
before=snapshot()
def guarded_application(environ,start_response):
    # Freeze only this read-only synthetic test's display instant, so exact
    # expiration boundary can be exercised reproducibly.
    with patch("core.access_views.timezone.now",return_value=now),timezone.override("Europe/Berlin"):
        response=application(environ,start_response)
        assert environ["REQUEST_METHOD"]!="POST", "unexpected grant write request"
        assert snapshot()==before, "grant or audit mutated during read-only test"
        return response
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass
with make_server("127.0.0.1",8802,guarded_application,handler_class=QuietHandler) as server:
    print(json.dumps({"cases":cases,"url":reverse("grants")}),flush=True)
    server.serve_forever()
