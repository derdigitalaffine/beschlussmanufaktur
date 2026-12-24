from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied,ValidationError
from django.http import HttpResponse,Http404
from django.shortcuts import get_object_or_404,render,redirect
from django.utils.safestring import mark_safe
from django.views.decorators.http import require_http_methods,require_GET
from .models import Meeting,Minutes,MinutesVersion
from .permissions import active_context
from .meetings_service import meeting_access
from .minutes_service import create,change,renderable_minutes
from .document_export import export
from .templates_service import render_markdown


_MINUTES_STATUS = {
    "draft": ("Entwurf", "attention"),
    "scribe_checked": ("Durch Schriftführung geprüft", "info"),
    "approved": ("Durch Vorsitz geprüft", "success"),
}


def _minutes_status(state, fallback):
    return _MINUTES_STATUS.get(state, (fallback, "neutral")) if isinstance(state, str) else (fallback, "neutral")

@login_required
@require_http_methods(['GET','POST'])
def workspace(request,meeting_id):
    obj=get_object_or_404(Meeting,pk=meeting_id);context=active_context(request)
    if not meeting_access(context,'private',obj):raise PermissionDenied
    minutes=Minutes.objects.filter(meeting=obj).first();error=None;pending=None;action=None
    if request.method=='POST':
        try:
            action=request.POST.get('action')
            if action=='create':create(context,obj.pk,int(request.POST.get('meeting_version',0)))
            else:
                if not minutes:raise ValidationError('Noch keine Niederschrift.')
                pending={'markdown':request.POST.get('markdown',''),'public_markdown':request.POST.get('public_markdown',''),'kind':request.POST.get('kind','result')}
                if action == 'scribe_check' and any(
                    field in request.POST and pending[field].replace('\r\n', '\n') != getattr(minutes, field).replace('\r\n', '\n')
                    for field in ('markdown', 'public_markdown', 'kind')
                ):
                    raise ValidationError('Bitte zuerst die geänderte Fassung speichern und anschließend prüfen.')
                change(context,minutes.pk,int(request.POST.get('version',0)),action,request.POST.get('reason',''),pending,request.POST.get('correction_meeting') or None)
        except (ValidationError,ValueError) as e:error=' '.join(e.messages) if isinstance(e,ValidationError) else 'Fassung prüfen.'
        else:return redirect('minutes',meeting_id=obj.pk)
        obj=get_object_or_404(Meeting,pk=meeting_id)
        context=active_context(request)
        if not meeting_access(context,'private',obj):raise PermissionDenied
        minutes=Minutes.objects.filter(meeting=obj).first()
    editable = (obj.leading_server == settings.SERVER_ROLE and obj.state != 'return_pending'
                and meeting_access(context, 'protocol', obj) and request.user.pk in (obj.scribe_id, obj.chair_id))
    versions=minutes.versions.select_related('actor', 'correction_meeting').order_by('-version') if minutes else []
    chosen = None
    requested_versions = request.GET.getlist("version") if request.method == "GET" else []
    if minutes and len(requested_versions) == 1:
        requested = requested_versions[0]
        if 1 <= len(requested) <= 10 and requested.isascii() and requested.isdecimal():
            number = int(requested)
            if 0 < number <= 2**31 - 1:
                chosen = versions.filter(version=number).first()
    archive_unavailable = bool(requested_versions and chosen is None)
    if archive_unavailable:
        shown = {}
    elif chosen:
        shown = chosen.snapshot
    elif minutes:
        shown = {'markdown':minutes.markdown,'public_markdown':minutes.public_markdown,'kind':minutes.kind}
    else:
        shown = {}
    # Rejected workflow actions must show the saved text for the current version.
    # Preserve user-authored text only for actual editing submissions, separately.
    pending_edit = None
    if error and pending is not None and action in ("save", "scribe_check") and minutes:
        pending_edit = {field: pending[field] for field in ("markdown", "public_markdown", "kind")
                        if field in request.POST}
    if minutes:
        minutes.ui_status, minutes.ui_tone = _minutes_status(minutes.state, "Weiterer Prüfstand")
        for version in versions:
            version.ui_status, version.ui_tone = _minutes_status(version.snapshot.get("state"), "Archivstand")
    can_publish=bool(editable and settings.SERVER_ROLE=='internal' and meeting_access(context,'invite',obj))
    return render(request,'minutes.html',{
        'context':context,'obj':obj,'minutes':minutes,'editable':editable,
        'can_publish':can_publish,'can_export':meeting_access(context,'export',obj),
        'error':error,'shown':shown,'pending_edit':pending_edit,
        'preview':mark_safe(render_markdown(renderable_minutes(shown.get('markdown',''), compact_roster=True))),
        'versions':versions,'chosen':chosen,'archive_unavailable':archive_unavailable,
        'corrections':Meeting.objects.filter(committee=obj.committee,starts_at__gt=obj.starts_at),
    })

@login_required
@require_GET
def download(request,meeting_id,version,format):
    obj=get_object_or_404(Meeting,pk=meeting_id);context=active_context(request)
    if not meeting_access(context,'private',obj) or not meeting_access(context,'export',obj):raise PermissionDenied
    v=get_object_or_404(MinutesVersion,minutes__meeting=obj,version=version)
    if format not in ('pdf','docx'):raise Http404
    label, _ = _minutes_status(v.snapshot.get("state"), "Archivstand")
    data,mime=export('Niederschrift · '+obj.title,renderable_minutes(v.snapshot['markdown']),format,
                     subtitle=f'Fassung {v.version} · {label}',organization_id=obj.organization_id,
                     suppress_body_title=True)
    response=HttpResponse(data,content_type=mime);response['Content-Disposition']=f'attachment; filename="niederschrift-{obj.pk}-{version}.{format}"';return response
