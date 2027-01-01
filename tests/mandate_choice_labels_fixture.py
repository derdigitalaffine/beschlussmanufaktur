"""Actual internal WSGI mandate choice labels; synthetic records only."""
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
from core.models import Mandate,Membership,Organization,RegistryRecord,User
from datetime import date
settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
call_command("migrate",verbosity=0)
cases=[]
start,end=date(2024,1,1),date(2029,12,31)
for i in range(4):
    org=Organization.objects.create(name=f"Fiktive Gemeinde {i}",kind="municipality")
    user=User.objects.create_user(username=f"synthetic-mandate-{i}",email=f"mandate-{i}@example.invalid")
    context=Membership.objects.create(organization=org,user=user,role="organization_admin")
    def record(kind,name,**extra):
        return RegistryRecord.objects.create(organization=org,kind=kind,name=name,**extra)
    committee=record("committee","Testrat "+str(i))
    term=record("term","Testperiode",starts_on=start,ends_on=end)
    function=record("function","Mitglied")
    def mandate(name,start_date=start,user=None,archived=False,substitutes_for=None):
        obj=Mandate.objects.create(committee=committee,term=term,function=function,
            starts_on=start_date,ends_on=end,user=user,person=None if user else record("person",name),
            archived=archived,substitutes_for=substitutes_for)
        label=f"{name} · {committee.name} · {term.name} · {function.name} · {start_date:%d.%m.%Y}–{end:%d.%m.%Y}"+(" · Historisch archiviert" if archived else "")
        return obj,{"id":str(obj.pk),"label":label,"start":start_date.isoformat()}
    matching=[]; chosen=None; excluded=[]
    if i<3:
        first,a=mandate("Gleichnamige Testperson")
        second,b=mandate("Gleichnamige Testperson",date(2025,1,1))
        account=User.objects.create_user(username=f"fixture-account-{i}",email=f"fixture-{i}@example.invalid",first_name="Fiktives",last_name="Konto")
        Membership.objects.create(user=account,organization=org,role="member")
        _,archive=mandate(f"Fiktives Konto (fixture-account-{i})",user=account,archived=True)
        matching=[a,b,archive]+[mandate(f"Testperson {n:02}")[1] for n in range(21)]
        matching.sort(key=lambda d:(d["start"],d["id"]))
        _,already=mandate("Bereits Vertretender",substitutes_for=first)
        excluded=[already]
        chosen=b
    person=record("person","Neu Vertretender "+str(i))
    client=Client()
    client.force_login(user)
    session=client.session
    session["context_id"]=str(context.pk)
    session.save()
    cases.append({"cookieName":settings.SESSION_COOKIE_NAME,"cookieValue":client.cookies[settings.SESSION_COOKIE_NAME].value,
        "choices":matching,"excluded":excluded,"chosen":chosen,"person":str(person.pk),"name":person.name,
        "committee":str(committee.pk),"term":str(term.pk),"function":str(function.pk),"org":org.name})
module=types.ModuleType("mandate_choice_labels_fixture_urls")
module.urlpatterns=urlpatterns+[path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")})]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass
with make_server("127.0.0.1",8799,get_wsgi_application(),handler_class=QuietHandler) as server:
    print(json.dumps({"cases":cases,"url":reverse("registry_new",args=["mandate"]),"registry":reverse("registry")}),flush=True)
    server.serve_forever()
