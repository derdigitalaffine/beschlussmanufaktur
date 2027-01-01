"""Actual internal WSGI sample-data preview. Synthetic fixtures, no removal."""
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
from config.urls import urlpatterns
from core import sample_data
from core.models import Membership,Organization,RegistryRecord,User
settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
call_command("migrate",verbosity=0)
cases=[]
for i,state in enumerate(("unchanged","changed","unmarked")):
    parent=Organization.objects.create(name=f"Fiktiver Verband {i}",kind="association")
    author=User.objects.create_user(username=f"synthetic-author-{i}",email=f"author-{i}@example.invalid")
    author_context=Membership.objects.create(user=author,organization=parent,role="organization_admin")
    admin=User.objects.create_user(username=f"synthetic-preview-admin-{i}",email=f"admin-{i}@example.invalid")
    context=Membership.objects.create(user=admin,organization=parent,role="organization_admin")
    bundle=sample_data.create(author,author_context)
    if state=="changed":
        RegistryRecord.objects.create(organization=bundle.organization,kind="room",name="Fiktive Ergänzung")
    if state=="unmarked":
        Organization.objects.filter(pk=bundle.organization_id).update(is_test_data=False)
    client=Client()
    client.force_login(admin)
    session=client.session
    session["context_id"]=str(context.pk)
    session.save()
    cases.append({"cookieName":settings.SESSION_COOKIE_NAME,"cookieValue":client.cookies[settings.SESSION_COOKIE_NAME].value,
        "state":state,"id":str(bundle.pk),"count":len(bundle.record_ids)})
module=types.ModuleType("sample_data_preview_fixture_urls")
module.urlpatterns=urlpatterns+[path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")})]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass
with make_server("127.0.0.1",8796,get_wsgi_application(),handler_class=QuietHandler) as server:
    print(json.dumps({"cases":cases,"url":reverse("sample_data")}),flush=True)
    server.serve_forever()
