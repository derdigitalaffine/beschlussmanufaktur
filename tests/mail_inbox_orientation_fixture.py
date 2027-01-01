"""Actual internal WSGI inbox; synthetic receipt records, no mail connection."""
import json
import os
import sys
import types
from pathlib import Path
from datetime import datetime,UTC,timedelta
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
from core.models import MailReceipt,Membership,Organization,User
settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
call_command("migrate",verbosity=0)
cases=[]
long_preview="Fiktiver <Anlage>\n"+"x"*3900+"\nVorschau Ende."
for i in range(3):
    org=Organization.objects.create(name=f"Fiktiver Verwaltungsverbund {i}",kind="association")
    admin=User.objects.create_user(username=f"synthetic-inbox-admin-{i}",email=f"inbox-{i}@example.invalid")
    context=Membership.objects.create(user=admin,organization=org,role="organization_admin")
    receipts=[]
    def add(uid,**data):
        item=MailReceipt.objects.create(organization=org,mailbox=f"synthetic-{i}",uidvalidity=1,uid=uid,**data)
        MailReceipt.objects.filter(pk=item.pk).update(received_at=datetime(2026,12,1,10,tzinfo=UTC)-timedelta(minutes=uid))
        receipts.append(str(item.pk))
    if i<2:
        add(1,category="delivery_report",subject="Gleicher Betreff",sender="Absender",preview=long_preview)
        add(2,category="unassigned",subject="Gleicher Betreff",sender="Absender",preview="Weitere Vorschau")
        add(3,category="too_large",subject="",sender="",preview="")
        add(4,category="unassigned",subject="Geprüfter Eingang",preview="",reviewed_at=timezone.now(),reviewed_by=admin)
        add(5,category="legacy",subject="Alte Kategorie",preview="")
        for uid in range(6,23):
            add(uid,category="unassigned",subject=f"Nachricht {uid}")
    client=Client()
    client.force_login(admin)
    session=client.session
    session["context_id"]=str(context.pk)
    session.save()
    cases.append({"cookieName":settings.SESSION_COOKIE_NAME,"cookieValue":client.cookies[settings.SESSION_COOKIE_NAME].value,
        "ids":receipts,"org":org.name})
other=Organization.objects.create(name="Andere Gemeinde",kind="association")
MailReceipt.objects.create(organization=other,mailbox="foreign",uidvalidity=1,uid=1,category="unassigned",subject="Nicht im Arbeitskontext")
module=types.ModuleType("mail_inbox_orientation_fixture_urls")
module.urlpatterns=urlpatterns+[path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")})]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass
with make_server("127.0.0.1",8791,get_wsgi_application(),handler_class=QuietHandler) as server:
    print(json.dumps({"cases":cases,"url":reverse("mail_inbox"),"preview":long_preview}),flush=True)
    server.serve_forever()
