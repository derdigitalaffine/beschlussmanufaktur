from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied,ValidationError
from django.db import transaction
from django.http import Http404, HttpResponseBadRequest, HttpResponseRedirect
from django.shortcuts import get_object_or_404,render,redirect
from django.utils.safestring import mark_safe
from django.urls import reverse
from urllib.parse import urlencode
from django.views.decorators.http import require_http_methods
from django.utils import timezone
from . import meeting_focus
from .models import Meeting,Template,ExternalDocument,WorkspaceEntry,PersonalNote,Notification
from .permissions import active_context,available_contexts
from .meetings_service import meeting_access
from .templates_service import template_access,render_markdown

def remember(context,kind,resource_id):
    WorkspaceEntry.objects.update_or_create(owner=context.user,context=context,kind=kind,resource_id=resource_id,defaults={'viewed_at':timezone.now()})

def resources(context,query=''):
    if not context or not available_contexts(context.user).filter(pk=context.pk).exists():raise PermissionDenied
    text=query.casefold();rows=[]
    meetings = (Meeting.objects.select_related("committee").filter(organization=context.organization)
                .annotate(focus_priority=meeting_focus.priority()))
    for obj in meetings:
        if meeting_access(context,'read',obj) and text in (' '.join((obj.title or '',obj.committee.name or '',obj.location or ''))).casefold():
            meeting_state={'preparation':'In Vorbereitung','invited':'Eingeladen','live':'Sitzung läuft','finished':'Beendet','return_pending':'Rückgabe ausstehend'}
            rows.append({
                'id':obj.pk,'kind':'meeting','title':obj.title,
                'subtitle':obj.committee.name,
                'url':f'/sitzungen/{obj.pk}/','starts_at':obj.starts_at,
                'location':obj.location,'version':obj.version,
                'focus_priority':obj.focus_priority,'live':obj.focus_priority==meeting_focus.LIVE,
                'status_label':('Sitzung unterbrochen' if obj.state=='live' and obj.paused
                                else meeting_state.get(obj.state,'Anderer Sitzungsstand')),
            })
    if settings.SERVER_ROLE=='internal':
        for obj in Template.objects.select_related('organization','kind','author','unit').filter(organization=context.organization):
            if template_access(context,'read',obj) and text in (' '.join((obj.subject or '',obj.number or '',obj.markdown or ''))).casefold():
                template_state={'draft':'Entwurf','review':'In Prüfung','returned':'Zurückgegeben','ready':'Bereitgestellt'}
                rows.append({
                    'id':obj.pk,'kind':'template','title':obj.subject,'subtitle':obj.number,
                    'url':f'/vorlagen/{obj.pk}/','version':obj.version,
                    'status_label':template_state.get(obj.state,'Anderer Bearbeitungsstand'),
                })
    else:
        for obj in ExternalDocument.objects.all():
            if 'read' in obj.permissions.get(str(context.pk),[]) and text in (' '.join((obj.title or '',obj.number or '',obj.markdown or ''))).casefold():
                rows.append({
                    'id':obj.pk,'kind':'template','title':obj.title,'subtitle':obj.number,'version':obj.version,
                    'url':f'/dokumente/{obj.pk}/','status_label':'Zum Lesen bereitgestellt',
                })
    return rows

@login_required
@require_http_methods(['GET','POST'])
def desk(request):
    context = active_context(request)
    if request.method == 'POST':
        # Recompute permission independent of a filtered search.
        target = next((row for row in resources(context)
                       if row['kind'] == request.POST.get('kind')
                       and str(row['id']) == request.POST.get('resource_id')), None)
        if not target:
            raise PermissionDenied
        desired = request.POST.get('favorite')
        if desired not in ('0', '1'):
            return HttpResponseBadRequest(
                'Favoritenaktion fehlt oder ist ungültig. Bitte laden Sie den Arbeitsbereich neu.',
                content_type='text/plain; charset=utf-8')
        scope = dict(owner=request.user, context=context, kind=target['kind'], resource_id=target['id'])
        if desired == '1':
            WorkspaceEntry.objects.update_or_create(**scope, defaults={'favorite': True})
        else:
            WorkspaceEntry.objects.filter(**scope, favorite=True).update(favorite=False)
        # Preserve only the bounded search term, never a client-supplied return URL.
        search=request.POST.get('q','')[:100].strip()
        url=reverse('member_desk')
        return HttpResponseRedirect(url+('?' + urlencode({'q':search}) if search else ''))
    query = request.GET.get('q', '')[:100]
    rows = resources(context, query)
    entries={(entry.kind,entry.resource_id):entry for entry in WorkspaceEntry.objects.filter(owner=request.user,context=context)}
    for row in rows:row['favorite']=bool(entries.get((row['kind'],row['id'])) and entries[(row['kind'],row['id'])].favorite);row['viewed_at']=entries.get((row['kind'],row['id'])).viewed_at if (row['kind'],row['id']) in entries else None
    favorites=[row for row in rows if row['favorite']];recent=sorted([row for row in rows if row['viewed_at']],key=lambda row:row['viewed_at'],reverse=True)[:8]
    next_meeting = min(
        (row for row in rows if row["kind"] == "meeting" and row["focus_priority"] < meeting_focus.INACTIVE),
        key=lambda row: (row["focus_priority"], row["starts_at"], str(row["id"])),
        default=None,
    )
    return render(request,'member_desk.html',{
        'context':context,'objects':rows,'favorites':favorites,'recent':recent,
        'next_meeting':next_meeting,'query':query,
        'notifications':Notification.objects.filter(user=request.user,read_at__isnull=True).order_by('-created_at')[:20],
    })

@transaction.atomic
def save_note(context,meeting_id,version,text):
    obj=Meeting.objects.get(pk=meeting_id)
    if not meeting_access(context,'read',obj):raise PermissionDenied
    if not isinstance(text,str) or len(text)>100000:raise ValidationError('Notiz zu groß.')
    # Lock the owner to serialize initial creation as well as updates.
    from .models import User
    User.objects.select_for_update().get(pk=context.user_id)
    note=PersonalNote.objects.select_for_update().filter(owner=context.user,context=context,meeting=obj).first()
    if not note:
        if version!=0:raise ValidationError('Notizstand geändert.')
        return PersonalNote.objects.create(owner=context.user,context=context,meeting=obj,markdown=text)
    if note.version!=version:raise ValidationError('Notiz wurde auf einem anderen Gerät geändert; lokalen Text vergleichen.')
    note.markdown=text;note.version+=1;note.save();return note

@login_required
@require_http_methods(['GET','POST'])
def note(request,meeting_id):
    context=active_context(request);obj=get_object_or_404(Meeting,pk=meeting_id)
    if not meeting_access(context,'read',obj):raise PermissionDenied
    personal=PersonalNote.objects.filter(owner=request.user,context=context,meeting=obj).first()
    error=None;pending=None;status=200
    if request.method=='POST':
        submitted=request.POST.get('markdown','')
        submitted_version=None
        try:
            submitted_version=int(request.POST.get('version',0))
            save_note(context,obj.pk,submitted_version,submitted)
        except (ValidationError,ValueError) as e:
            # Authorization and note version may have changed while saving.
            current_context=active_context(request)
            obj=get_object_or_404(Meeting,pk=meeting_id)
            if (not current_context or current_context.pk!=context.pk
                    or not meeting_access(current_context,'read',obj)):
                raise PermissionDenied
            context=current_context
            personal=PersonalNote.objects.filter(owner=request.user,context=context,meeting=obj).first()
            current_version=personal.version if personal else 0
            status=409 if submitted_version is not None and submitted_version!=current_version else 400
            error=' '.join(e.messages) if isinstance(e,ValidationError) else 'Stand prüfen.'
            pending=submitted
        else:return redirect('personal_note',meeting_id=obj.pk)
    text=personal.markdown if personal else ''
    WorkspaceEntry.objects.update_or_create(owner=request.user,context=context,kind='meeting',resource_id=obj.pk,defaults={'viewed_at':timezone.now()})
    return render(request,'personal_note.html',{'context':context,'obj':obj,'version':personal.version if personal else 0,'text':text,'preview':mark_safe(render_markdown(text)),'error':error,'pending':pending},status=status)
