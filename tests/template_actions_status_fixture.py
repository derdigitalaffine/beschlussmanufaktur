"""Real internal WSGI template actions with synthetic users, no publication."""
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
from core.models import Membership, Organization, Publication, ReviewStep, Template, TemplateComment, TemplateKind, TemplateParticipant, User, AuditEvent
from core.templates_service import archive
from core.workflow import submit
settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
call_command("migrate",verbosity=0)
cases=[]
completed_ids=[]
for i in range(3):
    org=Organization.objects.create(name=f"Fiktive Gemeinde {i}",kind="municipality")
    author=User.objects.create_user(username=f"synthetic-author-{i}",email=f"author-{i}@example.invalid")
    reviewer=User.objects.create_user(username=f"synthetic-reviewer-{i}",email=f"reviewer-{i}@example.invalid")
    clerk=User.objects.create_user(username=f"synthetic-clerk-{i}",email=f"clerk-{i}@example.invalid")
    a=Membership.objects.create(user=author,organization=org,role="author")
    r=Membership.objects.create(user=reviewer,organization=org,role="reviewer")
    c=Membership.objects.create(user=clerk,organization=org,role="clerk")
    kind=TemplateKind.objects.create(organization=org,name="Test-Vorlage",workflow=[
        {"name":"Fachprüfung","role":"reviewer","group":1},
        {"name":"Fachprüfung","role":"reviewer","group":1},
        {"name":"Spätere Prüfung","role":"reviewer","group":2}])
    obj=Template.objects.create(organization=org,kind=kind,author=author,subject=f"Fiktiver Gegenstand {i}",
        markdown="Interner Testtext",public_markdown="Fiktive öffentliche Fassung",classification="public_planned")
    archive(obj,author,"Fiktiver Entwurf")
    submit(a,obj.pk,1)
    TemplateParticipant.objects.get_or_create(template=obj,membership=r,defaults={"actions":["read"]})
    already=TemplateComment.objects.create(template=obj,author=author,version=1,text="Frühere Aufgabe",task_assignee=reviewer,completed_at=timezone.now()-timedelta(hours=2))
    mine=TemplateComment.objects.create(template=obj,author=author,version=1,text="Eigene Aufgabe",task_assignee=reviewer)
    other=TemplateComment.objects.create(template=obj,author=author,version=1,text="Andere Aufgabe",task_assignee=clerk)
    completed_ids.append(mine.pk)
    def cookie(membership):
        client=Client()
        client.force_login(membership.user)
        session=client.session
        session["context_id"]=str(membership.pk)
        session.save()
        return dict(cookieName=settings.SESSION_COOKIE_NAME,cookieValue=client.cookies[settings.SESSION_COOKIE_NAME].value)
    cases.append(dict(url=reverse("template_detail",args=[obj.pk]),mine=reverse("template_task_complete",args=[mine.pk]),
        already=reverse("template_task_complete",args=[already.pk]),other=reverse("template_task_complete",args=[other.pk]),
        review=cookie(r),author=cookie(a)))
def snapshot():
    return (list(Template.objects.order_by("pk").values()),list(ReviewStep.objects.order_by("pk").values()),
        list(Publication.objects.order_by("pk").values()),list(AuditEvent.objects.order_by("pk").values()),
        list(TemplateComment.objects.exclude(pk__in=completed_ids).order_by("pk").values()),
        list(TemplateComment.objects.filter(pk__in=completed_ids).order_by("pk").values("pk","text","version","template_id","task_assignee_id")))
before=snapshot()
def unchanged(request):
    return JsonResponse({"unchanged":snapshot()==before,"completed":TemplateComment.objects.filter(pk__in=completed_ids,completed_at__isnull=False).count()})
module=types.ModuleType("template_actions_status_fixture_urls")
module.urlpatterns=urlpatterns+[path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")}),path("__fixture__/unchanged/",unchanged)]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        pass
with make_server("127.0.0.1",8807,get_wsgi_application(),handler_class=QuietHandler) as server:
    print(json.dumps({"cases":cases}),flush=True)
    server.serve_forever()
