"""Actual internal WSGI person profile worklist; synthetic records only."""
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
from core.models import PersonProfile,PublicRecord,AuditEvent,Membership,Organization,User
from datetime import date
from django.db import connection
from django.test.utils import CaptureQueriesContext
settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
call_command("migrate",verbosity=0)
cases=[]
for i in range(4):
    org=Organization.objects.create(name=f"Fiktive Gemeinde {i}",kind="association")
    admin=User.objects.create_user(username=f"synthetic-profile-admin-{i}",email=f"admin-{i}@example.invalid")
    context=Membership.objects.create(organization=org,user=admin,role="organization_admin")
    expected=[]
    if i<3:
        for index in range(24):
            obj=PersonProfile.objects.create(organization=org,name="Gleicher Name",function=f"Funktion {index:02}",
                faction=f"Gruppe {index:02}",starts_on=date(2025,1,1),ends_on=date(2029,12,31),
                photo="A"*100000,contact=f"Fiktiver nicht aufzulistender Kontakt {i}-{index}",
                published=index%2==0,public_fields=["name"])
            expected.append({"id":str(obj.pk),"function":obj.function,"faction":obj.faction,"contact":obj.contact,
                "published":obj.published,"url":reverse("person_profile",args=[obj.pk])})
        expected.sort(key=lambda d:d["id"])
    client=Client()
    client.force_login(admin)
    session=client.session
    session["context_id"]=str(context.pk)
    session.save()
    cases.append({"cookieName":settings.SESSION_COOKIE_NAME,"cookieValue":client.cookies[settings.SESSION_COOKIE_NAME].value,
        "profiles":expected,"org":org.name})
module=types.ModuleType("person_profile_worklist_fixture_urls")
module.urlpatterns=urlpatterns+[path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")})]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
application=get_wsgi_application()
list_url=reverse("person_profiles")
def snapshot():
    return list(PersonProfile.objects.order_by("pk").values()),PublicRecord.objects.count(),AuditEvent.objects.count()
before=snapshot()
def guarded_application(environ,start_response):
    if environ["REQUEST_METHOD"]=="GET" and environ["PATH_INFO"]==list_url:
        with CaptureQueriesContext(connection) as captured:
            response=application(environ,start_response)
        table=PersonProfile._meta.db_table
        selects=[q["sql"] for q in captured.captured_queries if f'FROM "{table}"' in q["sql"] and q["sql"].lstrip().upper().startswith("SELECT")]
        assert len(selects)==1, "unexpected profile query count"
        select=selects[0].split(" FROM ",1)[0]
        for field in ("photo","contact","user_id","identity_id","public_fields"):
            assert f'"{field}"' not in select, "unexpected full profile projection"
    else:
        response=application(environ,start_response)
    if environ["REQUEST_METHOD"]=="POST" or environ["PATH_INFO"]==list_url:
        assert snapshot()==before, "unexpected profile/public/audit mutation"
    return response
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass
with make_server("127.0.0.1",8803,guarded_application,handler_class=QuietHandler) as server:
    print(json.dumps({"cases":cases,"url":list_url}),flush=True)
    server.serve_forever()
