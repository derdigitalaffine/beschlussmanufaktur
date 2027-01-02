"""Real loopback template/meeting exports, synthetic table source and archives."""
import json, os, sys, types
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
from core.models import Organization,User,Membership,RegistryRecord,Meeting,AgendaItem,MeetingInvitation,InvitationDelivery,AuditEvent,Template,TemplateKind,TemplateVersion
from core.meetings_service import issue
from core.templates_service import archive
settings.ALLOWED_HOSTS=["localhost","127.0.0.1"]
settings.SESSION_COOKIE_SECURE=False
settings.CSRF_COOKIE_SECURE=False
call_command("migrate",verbosity=0)
cases=[]
def session(user,context):
    client=Client();client.force_login(user)
    s=client.session;s["context_id"]=str(context.pk);s.save()
    return dict(cookieName=settings.SESSION_COOKIE_NAME,cookieValue=client.cookies[settings.SESSION_COOKIE_NAME].value)
def source(cols,count):
    columns=[f"K{col:02d}" for col in range(1,cols+1)]
    lines=["| "+" | ".join(columns)+" |","| "+" | ".join("---" for _ in columns)+" |"]
    for row in range(1,count+1):
        values=[f"R{row:02d}S{col:02d}" for col in range(1,cols+1)]
        if cols==17 and row==2:
            values[6]+="<br>Änderung & Prüfung<br>"+" ".join(f"L{i:04d}Z" for i in range(1,241))+"<br>Schlussmarke"
        lines.append("| "+" | ".join(values)+" |")
    return "Einleitung vor der Tabelle.\n\n"+"\n".join(lines)+"\n\nSchluss nach der Tabelle."
for i in range(3):
    org=Organization.objects.create(name=f"Fiktive Gemeinde {i}",kind="municipality")
    author=User.objects.create_user(username=f"author-{i}",email=f"author-{i}@example.invalid")
    clerk=User.objects.create_user(username=f"clerk-{i}",email=f"clerk-{i}@example.invalid")
    chair=User.objects.create_user(username=f"chair-{i}",email=f"chair-{i}@example.invalid")
    a=Membership.objects.create(organization=org,user=author,role="author")
    c=Membership.objects.create(organization=org,user=clerk,role="clerk")
    Membership.objects.create(organization=org,user=chair,role="chair")
    committee=RegistryRecord.objects.create(organization=org,kind="committee",name="Fiktiver Rat")
    kind=TemplateKind.objects.create(organization=org,name="Fiktive Beschlussvorlage")
    rows=[]
    for cols,count in ((8,3),(9,32),(17,4)):
        markdown=source(cols,count)
        template=Template.objects.create(organization=org,kind=kind,author=author,subject=f"Fiktive Tabelle {cols} Spalten",markdown=markdown,state="ready",classification="internal",version=1)
        version=archive(template,author,"Fiktive Archivfassung")
        start=timezone.now()+timedelta(days=30)
        meeting=Meeting.objects.create(organization=org,committee=committee,title=f"Fiktive Sitzung {cols}",starts_at=start,ends_at=start+timedelta(hours=1),
            location="Fiktiver Saal",chair=chair,scribe=clerk,created_by=clerk,statutory_count=13)
        AgendaItem.objects.create(meeting=meeting,title="Fiktiver Tabellen-TOP",position=1,public=True,proposed_by=clerk,template=template)
        invitation=issue(c,meeting.pk,meeting.version)
        assert invitation.snapshot["items"][0]["template"]["markdown"]==version.snapshot["markdown"]
        assert InvitationDelivery.objects.filter(invitation=invitation,user=clerk).exists()
        rows.append(dict(cols=cols,count=count,templateId=str(template.pk),detail=reverse("template_detail",args=[template.pk]),
            exports={fmt:reverse("template_export",args=[template.pk,fmt]) for fmt in ("pdf","docx")},
            meetingId=str(meeting.pk),meeting=reverse("meeting_detail",args=[meeting.pk]),packet=reverse("meeting_invitation_download",args=[invitation.pk,"pdf"])))
    cases.append(dict(author=session(author,a),clerk=session(clerk,c),rows=rows))
def snapshot():
    return (list(Template.objects.order_by("pk").values()),list(TemplateVersion.objects.order_by("pk").values()),
        list(Meeting.objects.order_by("pk").values()),list(MeetingInvitation.objects.order_by("pk").values()),
        list(InvitationDelivery.objects.order_by("pk").values()),AuditEvent.objects.count())
before=snapshot()
def state(request):return JsonResponse({"unchanged":snapshot()==before})
module=types.ModuleType("wide_table_export_fixture_urls")
module.urlpatterns=urlpatterns+[path("static/<path:path>",serve,{"document_root":str(ROOT/"backend"/"static")}),path("__fixture__/state/",state)]
sys.modules[module.__name__]=module
settings.ROOT_URLCONF=module.__name__
from wsgiref.simple_server import make_server,WSGIRequestHandler
class QuietHandler(WSGIRequestHandler):
    def log_message(self,format,*args):pass
with make_server("127.0.0.1",8824,get_wsgi_application(),handler_class=QuietHandler) as server:
    print(json.dumps({"cases":cases}),flush=True)
    server.serve_forever()
