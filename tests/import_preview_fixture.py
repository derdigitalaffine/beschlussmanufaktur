"""Real internal import browser fixture with harmless synthetic CSV only."""
import json, os, sys, types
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
from config.urls import urlpatterns
from core.models import Organization,User,Membership,RegistryRecord,PersonProfile,ImportBatch,Invitation,InvitationDispatch,AuditEvent
settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
settings.EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"
call_command("migrate",verbosity=0)
cases=[]
for i in range(3):
    org=Organization.objects.create(name=f"Fiktive Gemeinde {i}",kind="municipality")
    user=User.objects.create_user(username=f"synthetic-import-admin-{i}",email=f"admin-{i}@example.invalid")
    context=Membership.objects.create(organization=org,user=user,role="organization_admin")
    client=Client();client.force_login(user)
    session=client.session;session["context_id"]=str(context.pk);session.save()
    cases.append(dict(org=str(org.pk),cookieName=settings.SESSION_COOKIE_NAME,cookieValue=client.cookies[settings.SESSION_COOKIE_NAME].value))
def state(request):
    return JsonResponse(dict(rows=[dict(org=str(org.pk),
        registry=list(RegistryRecord.objects.filter(organization=org).order_by("name").values_list("name",flat=True)),
        people=list(PersonProfile.objects.filter(organization=org).order_by("name").values_list("name",flat=True)),
        batches=[dict(id=str(b.pk),kind=b.kind,applied=b.applied_at is not None,rows=len(b.rows),
            audits=AuditEvent.objects.filter(action="import.applied",object_id=str(b.pk)).count()) for b in ImportBatch.objects.filter(organization=org).order_by("created_at")])
        for org in Organization.objects.all()],invites=Invitation.objects.count(),dispatches=InvitationDispatch.objects.count(),users=User.objects.count(),memberships=Membership.objects.count()))
module=types.ModuleType("import_preview_fixture_urls")
module.urlpatterns=urlpatterns+[path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")}),path("__fixture__/state/",state)]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):pass
with make_server("127.0.0.1",8826,get_wsgi_application(),handler_class=QuietHandler) as server:
    print(json.dumps({"cases":cases,"url":reverse("imports")}),flush=True)
    server.serve_forever()
