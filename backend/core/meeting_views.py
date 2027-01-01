from urllib.parse import urlencode

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError,PermissionDenied
from django.db import transaction
from django.http import HttpResponse,Http404
from django.shortcuts import get_object_or_404,redirect,render
from django.utils import timezone
from django.utils.safestring import mark_safe
from django.urls import reverse
from django.db.models import Max
from django.views.decorators.http import require_http_methods,require_POST
from . import meeting_focus
from .agenda_numbering import agenda_numbers, grouped_agenda
from .models import Meeting,AgendaItem,MeetingInvitation,MeetingAmendment,MeetingGuest,Membership,RegistryRecord,Template,AuditEvent,User
from .permissions import active_context,available_contexts
from .meetings_service import meeting_access,lock_meeting,save_item,issue,approve_amendment,meeting_snapshot,invitation_letter,invitation_notice,agenda_item_snapshot,paper_markdown,personal_invitation_deliveries
from .templates_service import template_access,render_markdown
from .document_export import export
from .invitation_letter import invitation_document

class MeetingForm(forms.ModelForm):
    expected_version=forms.IntegerField(widget=forms.HiddenInput,min_value=1)
    short_notice_min_hours=forms.IntegerField(label="Örtliche Mindestfrist bei Dringlichkeit (Stunden)", required=False, min_value=1, max_value=96, help_text="Nur bei örtlicher Vorgabe eintragen, z. B. 24 für den Verbandsgemeinderat Otterbach-Otterberg.")
    class Meta:
        model=Meeting
        fields=['committee','title','starts_at','ends_at','room','location','chair','scribe','statutory_count','invitation_days','proposal_deadline','release_deadline','public_notice','public_enabled']
        labels={'committee':'Gremium','title':'Sitzungsbezeichnung','starts_at':'Beginn','ends_at':'Geplantes Ende','room':'Raum','location':'Ort / Adresse','chair':'Vorsitz','scribe':'Schriftführung','statutory_count':'Gesetzliche Mitgliederzahl','invitation_days':'Volle Kalendertage Einladungsfrist','proposal_deadline':'Vorlagenschluss','release_deadline':'Freigabeschluss','public_notice':'Öffentliche Bekanntmachung','public_enabled':'Bekanntmachung öffentlich bereitstellen'}
        widgets={x:forms.DateTimeInput(attrs={'type':'datetime-local'},format='%Y-%m-%dT%H:%M') for x in ['starts_at','ends_at','proposal_deadline','release_deadline']}
    def __init__(self,*args,organization,**kwargs):
        super().__init__(*args,**kwargs);self.instance.organization=organization
        self.fields['committee'].queryset=RegistryRecord.objects.filter(organization=organization,kind='committee',archived=False)
        self.fields['room'].queryset=RegistryRecord.objects.filter(organization=organization,kind='room',archived=False)
        people=User.objects.filter(pk__in=Membership.objects.filter(organization=organization).values('user_id'))
        self.fields['chair'].queryset=people.filter(memberships__organization=organization,memberships__role__in=['chair','mayor','local_mayor'],memberships__revoked_at__isnull=True,is_active=True).distinct()
        self.fields['scribe'].queryset=people.filter(memberships__organization=organization,memberships__role='clerk',memberships__revoked_at__isnull=True,is_active=True).distinct()
        self.fields['invitation_days'].max_value=60
        self.fields['statutory_count'].max_value=1000
        self.initial.setdefault("short_notice_min_hours", self.instance.rules.get("short_notice_min_hours"))

    def save(self, commit=True):
        self.instance.rules = {**self.instance.rules}
        minimum = self.cleaned_data["short_notice_min_hours"]
        if minimum is None:
            self.instance.rules.pop("short_notice_min_hours", None)
        else:
            self.instance.rules["short_notice_min_hours"] = minimum
        return super().save(commit=commit)

class AgendaForm(forms.ModelForm):
    expected_version=forms.IntegerField(widget=forms.HiddenInput,min_value=1)
    class Meta:
        model=AgendaItem
        fields=['position','parent','title','public_title','public','template','markdown','estimated_minutes','removed']
        labels={'position':'Reihenfolge innerhalb des Sitzungsteils','parent':'Unterpunkt zu','title':'Interner / öffentlicher Betreff','public_title':'Unverfänglicher Bekanntmachungstitel bei nichtöffentlichem TOP','public':'Öffentlicher Teil','template':'Bereitgestellte Vorlage','markdown':'Weitere Sitzungsunterlage (Markdown)','estimated_minutes':'Geplante Minuten','removed':'Im Entwurf entfernen'}
    def __init__(self,*args,meeting,context,**kwargs):
        super().__init__(*args,**kwargs);self.instance.meeting=meeting;self.instance.proposed_by=context.user
        self.fields['parent'].queryset=AgendaItem.objects.filter(meeting=meeting,removed=False).exclude(pk=self.instance.pk)
        ids=[t.pk for t in Template.objects.filter(state='ready').select_related('kind','organization','unit') if template_access(context,'read',t)]
        self.fields['template'].queryset=Template.objects.filter(pk__in=ids).select_related('kind','organization')
        def template_label(template):
            identity = template.number or 'Ohne Vorlagennummer'
            parts = [template.subject, template.organization.name, template.kind.name,
                     identity, f'Fassung {template.version}', template.get_classification_display()]
            if template.reference:
                parts.append(f'AZ {template.reference}')
            return ' · '.join(parts)
        self.fields['template'].label_from_instance=template_label

MEETING_LIST_STATES = {
    'preparation': ('In Vorbereitung', 'attention'),
    'invited': ('Eingeladen', 'info'),
    'live': ('Sitzung läuft', 'success'),
    'finished': ('Beendet', 'neutral'),
    'return_pending': ('Rückgabe ausstehend', 'attention'),
}


def _meeting_list_filters(values):
    query = values.get('q', '')[:100].strip()
    state = values.get('state', '')[:30]
    filters = {}
    if query:
        filters['q'] = query
    if state in MEETING_LIST_STATES:
        filters['state'] = state
    return filters


@login_required
@require_http_methods(['GET'])
def index(request):
    context=active_context(request)
    if not context:raise PermissionDenied
    list_filters = _meeting_list_filters(request.GET)
    query, state = list_filters.get('q', ''), list_filters.get('state', '')
    candidates = (Meeting.objects.filter(organization=context.organization)
                  .select_related('committee', 'chair', 'scribe')
                  .annotate(focus_priority=meeting_focus.priority()))
    accessible = [m for m in candidates if meeting_access(context, 'read', m)]
    counts={key:0 for key in MEETING_LIST_STATES}
    for obj in accessible:
        if obj.state in counts:counts[obj.state]+=1
        obj.ui_status,obj.ui_tone=MEETING_LIST_STATES.get(obj.state,('Weiterer Stand','neutral'))
        if obj.focus_priority == meeting_focus.LIVE and obj.paused:
            obj.ui_status = "Sitzung läuft · pausiert"
    # Same focus as Heute and Mein Arbeitsbereich; inactive rows stay searchable.
    accessible.sort(key=lambda obj: (
        obj.focus_priority,
        -obj.starts_at.timestamp() if obj.focus_priority == meeting_focus.INACTIVE else obj.starts_at.timestamp(),
    ))
    next_meeting = next((obj for obj in accessible if obj.focus_priority < meeting_focus.INACTIVE), None)
    rows=[m for m in accessible if (not state or m.state==state) and
          query.casefold() in ' '.join((m.title or '', m.committee.name or '', m.location or '')).casefold()]
    return render(request,'meetings.html',{
        'context':context,'meetings':rows,'can_plan':settings.SERVER_ROLE=='internal' and context.role=='clerk',
        'detail_filter_suffix': '?' + urlencode({'from_list': '1', **list_filters}) if list_filters else '',
        'query':query,'state':state,'state_filters':[
            {'value':key,'label':label,'count':counts[key]} for key,(label,_) in MEETING_LIST_STATES.items()
        ],'next_meeting':next_meeting,'accessible_count':len(accessible),
        'next_meeting_is_live': bool(next_meeting and next_meeting.focus_priority == meeting_focus.LIVE),
        'upcoming_count': sum(obj.focus_priority == meeting_focus.UPCOMING for obj in accessible),
    })

@login_required
@require_http_methods(['GET','POST'])
def edit(request,meeting_id=None):
    context=active_context(request)
    if not context:raise PermissionDenied
    if not meeting_id and context.role!='clerk':raise PermissionDenied
    obj=get_object_or_404(Meeting,pk=meeting_id,organization=context.organization) if meeting_id else Meeting(organization=context.organization,created_by=request.user)
    if meeting_id and not meeting_access(context,'plan',obj):raise PermissionDenied
    form=MeetingForm(request.POST if request.method=='POST' else None,organization=context.organization,instance=obj,initial={'expected_version':obj.version})
    if request.method=='POST' and form.is_valid():
        try:
            with transaction.atomic():
                if meeting_id:
                    old=lock_meeting(context,meeting_id,'plan',form.cleaned_data['expected_version'])
                    if old.state!='preparation':raise ValidationError('Nach Einladung nur dokumentierte Nachträge verwenden.')
                    form.instance.version=old.version+1
                elif not available_contexts(request.user).filter(pk=context.pk).exists():raise PermissionDenied
                saved=form.save();AuditEvent.objects.create(actor=request.user,action='meeting.planned',object_id=str(saved.pk),metadata={'version':saved.version,'committee':str(saved.committee_id),'starts_at':saved.starts_at.isoformat()})
        except ValidationError as e:form.add_error(None,ValidationError(e.messages))
        else:return redirect('meeting_detail',meeting_id=saved.pk)
    return render(request,'meeting_task.html', {'form': form, 'obj': obj if meeting_id else None, 'title': 'Sitzung bearbeiten' if meeting_id else 'Sitzung planen', 'submit': 'Planung speichern'})

@login_required
@require_http_methods(['GET'])
def detail(request,meeting_id):
    context=active_context(request);obj=get_object_or_404(Meeting,pk=meeting_id)
    if not meeting_access(context,'read',obj):raise PermissionDenied
    data=meeting_snapshot(obj,context)
    groups=grouped_agenda(data['items'])
    deliveries = personal_invitation_deliveries(context, request.user).filter(
        invitation__meeting=obj,
    ).select_related('invitation').order_by('-invitation__revision')
    from .member_views import remember
    remember(context,'meeting',obj.pk)
    obj.ui_status,obj.ui_tone=MEETING_LIST_STATES.get(obj.state,('Weiterer Sitzungsstand','neutral'))
    can_plan=settings.SERVER_ROLE=='internal' and meeting_access(context,'plan',obj)
    can_invite=settings.SERVER_ROLE=='internal' and meeting_access(context,'invite',obj)
    can_chair=settings.SERVER_ROLE=='internal' and meeting_access(context,'chair',obj)
    amendments=MeetingAmendment.objects.filter(meeting=obj) if meeting_access(context,'plan',obj) or meeting_access(context,'chair',obj) else []
    list_filters = _meeting_list_filters(request.GET) if request.GET.get('from_list') == '1' else {}
    calendar_url = reverse('meetings')
    if list_filters:
        calendar_url += '?' + urlencode(list_filters) + '#meetings-title'
    return render(request,'meeting_detail.html',{
        'calendar_url':calendar_url,'calendar_filtered':bool(list_filters),
        'context':context,'obj':obj,'data':data,'agenda_groups':groups,
        'can_return': meeting_access(context, 'protocol', obj), 'can_plan':can_plan,'can_invite':can_invite,'can_chair':can_chair,
        'amendments':amendments,'deliveries':deliveries,
        'participants':obj.roster.select_related('substitutes_for').order_by('name', 'id')
            if meeting_access(context, 'private', obj) else (),
        'memberships':Membership.objects.filter(organization=obj.organization).select_related('user'),
    })

@login_required
@require_http_methods(["GET"])
def agenda_read(request, meeting_id, item_id):
    context = active_context(request)
    obj = get_object_or_404(Meeting, pk=meeting_id)
    if not meeting_access(context, "read", obj):
        raise PermissionDenied
    items = obj.items.filter(removed=False).select_related("template")
    if not meeting_access(context, "private", obj):
        items = items.filter(public=True)
    item = get_object_or_404(items, pk=item_id)
    data = agenda_item_snapshot(item, context)
    numbering=agenda_numbers(items.values("id", "public", "position")).get(str(item.pk))
    if numbering is None:
        raise Http404
    data.update(numbering)
    template = data["template"]
    can_export = bool(settings.SERVER_ROLE == "internal" and template and item.template_id
                      and template["id"] == str(item.template_id)
                      and template_access(context, "export", item.template))
    attachments = []
    if template:
        if can_export:
            available = {str(pk): digest for pk, digest in item.template.attachments
                         .filter(removed_at__isnull=True, checked=True).values_list("pk", "digest")}
            for asset in template["attachments"]:
                href = (reverse("attachment_download", args=[asset["id"]])
                        if available.get(asset["id"]) == asset["digest"] else "")
                attachments.append({"name": asset["name"], "url": href})
        elif settings.SERVER_ROLE == "protected":
            from .models import ExternalDocument
            from .replica_views import document_access
            replica = ExternalDocument.objects.filter(pk=template["id"]).first()
            available = ({asset["id"]: asset["digest"] for asset in replica.attachments if asset["checked"]}
                         if replica and document_access(request, replica, "export") else {})
            for asset in template["attachments"]:
                href = (reverse("replica_asset", args=[template["id"], asset["id"]])
                        if available.get(asset["id"]) == asset["digest"] else "")
                attachments.append({"name": asset["name"], "url": href})
        else:
            attachments = [{"name": asset["name"], "url": ""} for asset in template["attachments"]]
    return render(request, "meeting_agenda_read.html", {
        "context": context, "obj": obj, "item": item, "data": data,
        "body": mark_safe(render_markdown(data["markdown"])),
        "template_body": mark_safe(render_markdown(template["markdown"])) if template else "",
        "can_plan": settings.SERVER_ROLE == "internal" and meeting_access(context, "plan", obj),
        "can_export_template": can_export, "attachments": attachments,
    })

@login_required
@require_http_methods(['GET','POST'])
def agenda(request,meeting_id,item_id=None):
    context=active_context(request);obj=get_object_or_404(Meeting,pk=meeting_id)
    if not meeting_access(context,'plan',obj):raise PermissionDenied
    item=get_object_or_404(AgendaItem,pk=item_id,meeting=obj) if item_id else AgendaItem(meeting=obj,proposed_by=request.user)
    if obj.state != 'preparation' or obj.leading_server != settings.SERVER_ROLE:
        messages.warning(request, 'Direkte Änderungen sind nur in der lokalen Vorbereitung möglich.')
        return redirect(reverse('meeting_detail', args=[obj.pk]) + '#tagesordnung')
    initial = {'expected_version': obj.version}
    if not item_id:
        initial['position'] = (obj.items.aggregate(last=Max('position'))['last'] or 0) + 1
    form = AgendaForm(request.POST if request.method == 'POST' else None,
                      meeting=obj, context=context, instance=item, initial=initial)
    # Include the edited item itself in numbering, even though it cannot
    # appear as its own parent choice. Match the current visible agenda order.
    labels = agenda_numbers(obj.items.filter(removed=False).values('id', 'public', 'position'))
    def parent_label(top):
        part = 'Öffentlicher Teil' if top.public else 'Nichtöffentlicher Teil'
        label = labels.get(str(top.pk), {}).get('display_label')
        prefix = label or f'Reihenfolge {top.position}'
        return f'{prefix} · {part} · {top.title}'
    form.fields['parent'].label_from_instance = parent_label
    form.fields['parent'].help_text = 'TOP-Nummern entsprechen dem aktuellen Entwurf im jeweiligen Sitzungsteil.'
    form.fields['position'].help_text = 'Kleinere Werte stehen weiter oben. Die TOP-Nummer ergibt sich aus der Reihenfolge im jeweiligen Sitzungsteil.'
    form.fields['public_title'].help_text = 'Bei nichtöffentlichen Punkten erforderlich. Keine vertraulichen Angaben eintragen.'
    if not item_id:
        form.fields.pop('removed')
    if request.method=='POST' and form.is_valid():
        try:
            saved = save_item(context, obj.pk, form.cleaned_data['expected_version'],
                              {name: form.cleaned_data[name] for name in form.Meta.fields if name in form.fields},
                              item.pk if item_id else None)
        except ValidationError as e:form.add_error(None,ValidationError(e.messages))
        else:
            messages.success(request, 'TOP aus dem Entwurf entfernt.' if saved.removed else 'Tagesordnungspunkt gespeichert.')
            anchor = 'tagesordnung' if saved.removed else f'agenda-top-{saved.pk}'
            return redirect(reverse('meeting_detail', args=[obj.pk]) + '#' + anchor)
    return render(request, 'meeting_task.html', {
        'form': form, 'obj': obj, 'agenda': True, 'item_id': item_id,
        'title': 'TOP bearbeiten' if item_id else 'TOP hinzufügen', 'submit': 'TOP speichern',
    })

class IssueForm(forms.Form):
    expected_version=forms.IntegerField(widget=forms.HiddenInput,min_value=1)
    reason=forms.CharField(label='Interne Begründung für Nachtrag oder Dringlichkeit',max_length=1000,required=False,widget=forms.Textarea,help_text='Wird dokumentiert, aber nicht in das Anschreiben übernommen.')
    exception_confirmed=forms.BooleanField(label='Dringlichkeit und örtliche Mindestfrist sind geprüft und bestätigt',required=False)
    confirm=forms.BooleanField(label='Vorsitz, Tagesordnung, Fassungen, Empfängerkreis, Bekanntmachung und fristgerechter Zugang sind geprüft')

@login_required
@require_http_methods(['GET','POST'])
def invite(request,meeting_id):
    context=active_context(request);obj=get_object_or_404(Meeting,pk=meeting_id)
    if not meeting_access(context,'invite',obj):raise PermissionDenied
    form=IssueForm(request.POST if request.method=='POST' else None,initial={'expected_version':obj.version})
    if request.method=='POST' and form.is_valid():
        try:issue(context,obj.pk,form.cleaned_data['expected_version'],form.cleaned_data['reason'],form.cleaned_data['exception_confirmed'])
        except ValidationError as e:form.add_error(None,ValidationError(e.messages))
        else:messages.success(request,'Einladungsstand fixiert; Versand wird im Hintergrund ausgeführt.');return redirect('meeting_detail',meeting_id=obj.pk)
    now = timezone.now()
    days, required = invitation_notice(obj, now)
    revision = (obj.invitations.aggregate(n=Max("revision"))["n"] or 0) + 1
    items = list(obj.items.filter(removed=False).only("public", "position", "title"))
    labels = agenda_numbers(items)
    for item in items:
        item.display_label = labels[str(item.pk)]["display_label"]
    letter = invitation_letter(obj, now, revision, days < required)
    brief = invitation_document({
        "title": obj.title, "organization": obj.organization.name, "committee": obj.committee.name,
        "location": obj.location or "Fehlt noch", "letter": letter,
        "starts_at": obj.starts_at.isoformat(), "ends_at": obj.ends_at.isoformat(),
    })
    return render(request, "meeting_invite.html", {
        "context": context, "form": form, "obj": obj,
        "public_items": [item for item in items if item.public],
        "private_items": [item for item in items if not item.public],
        "revision": revision, "days": max(days, 0), "required": required,
        "letter": letter, "brief": brief,
    })

class AmendmentForm(forms.Form):
    kind=forms.ChoiceField(label='Art der Änderung',choices=MeetingAmendment._meta.get_field('kind').choices)
    reason=forms.CharField(label='Begründung',max_length=1000,widget=forms.Textarea)
    title=forms.CharField(label='Neuer / berichtigter Titel',max_length=300,required=False)
    public_title=forms.CharField(label='Unverfänglicher Bekanntmachungstitel',max_length=300,required=False)
    public=forms.BooleanField(label='Öffentlicher Gegenstand',required=False)
    position=forms.IntegerField(label='Reihenfolge des neuen TOPs im Sitzungsteil',min_value=1,required=False)
    markdown=forms.CharField(label='Unterlage zu neuem Gegenstand',max_length=100000,required=False,widget=forms.Textarea)
    item=forms.ModelChoiceField(label='Betroffener TOP',queryset=AgendaItem.objects.none(),required=False)
    template=forms.ModelChoiceField(label='Zusätzliche Vorlagenfassung',queryset=Template.objects.none(),required=False)
    starts_at=forms.DateTimeField(label='Neuer Beginn',required=False,widget=forms.DateTimeInput(attrs={'type':'datetime-local'}))
    ends_at=forms.DateTimeField(label='Neues Ende',required=False,widget=forms.DateTimeInput(attrs={'type':'datetime-local'}))
    expected_version=forms.IntegerField(widget=forms.HiddenInput)
    def __init__(self,*args,meeting,context,**kwargs):
        super().__init__(*args,**kwargs);self.fields['item'].queryset=AgendaItem.objects.filter(meeting=meeting,removed=False)
        self.fields['template'].queryset=Template.objects.filter(pk__in=[t.pk for t in Template.objects.filter(state='ready') if template_access(context,'read',t)])
    def clean(self):
        data=super().clean();kind=data.get('kind')
        if kind in ('urgent','correction') and not data.get('title'):self.add_error('title','Titel erforderlich.')
        if kind=='urgent' and not data.get('position'):self.add_error('position','Reihenfolge erforderlich.')
        if kind in ('correction','remove','attachment') and not data.get('item'):self.add_error('item','Betroffener TOP erforderlich.')
        if kind=='attachment' and not data.get('template'):self.add_error('template','Vorlage erforderlich.')
        if kind=='reschedule' and (not data.get('starts_at') or not data.get('ends_at') or data['ends_at']<=data['starts_at']):self.add_error('starts_at','Gültiger neuer Zeitraum erforderlich.')
        return data
    def payload(self):
        d=self.cleaned_data
        return {name:(str(value.pk) if hasattr(value,'pk') else value.isoformat() if hasattr(value,'isoformat') else value) for name,value in {'title':d.get('title'),'public_title':d.get('public_title'),'public':d.get('public'),'position':d.get('position'),'markdown':d.get('markdown'),'item_id':d.get('item'),'template_id':d.get('template'),'starts_at':d.get('starts_at'),'ends_at':d.get('ends_at')}.items()}

@login_required
@require_http_methods(['GET','POST'])
def amendment(request,meeting_id):
    context=active_context(request);obj=get_object_or_404(Meeting,pk=meeting_id)
    if not meeting_access(context,'plan',obj) or obj.state!='invited':raise PermissionDenied
    form=AmendmentForm(request.POST if request.method=='POST' else None,meeting=obj,context=context,initial={'expected_version':obj.version})
    if request.method=='POST' and form.is_valid():
        try:
            with transaction.atomic():
                obj=lock_meeting(context,obj.pk,'plan',form.cleaned_data['expected_version'])
                change=MeetingAmendment.objects.create(meeting=obj,base_version=obj.version,kind=form.cleaned_data['kind'],reason=form.cleaned_data['reason'],data=form.payload(),requested_by=request.user)
                AuditEvent.objects.create(actor=request.user,action='meeting.amendment_requested',object_id=str(change.pk),metadata={'kind':change.kind,'reason':change.reason})
        except ValidationError as e:form.add_error(None,ValidationError(e.messages))
        else:return redirect('meeting_detail',meeting_id=obj.pk)
    return render(request,'meeting_task.html', {'form': form, 'obj': obj, 'title': 'Dokumentierten Nachtrag beantragen', 'submit': 'Nachtrag beantragen'})

@login_required
@require_POST
def approve(request,change_id):
    change=get_object_or_404(MeetingAmendment,pk=change_id)
    try:approve_amendment(active_context(request),change_id,request.POST.get('decision_record',''))
    except ValidationError as e:messages.error(request,str(e))
    return redirect('meeting_detail',meeting_id=change.meeting_id)

@login_required
@require_POST
def guest(request,meeting_id):
    context=active_context(request);obj=get_object_or_404(Meeting,pk=meeting_id)
    if not meeting_access(context,'plan',obj):raise PermissionDenied
    member=get_object_or_404(Membership,pk=request.POST.get('membership'),organization=obj.organization)
    if not available_contexts(member.user).filter(pk=member.pk).exists():raise PermissionDenied
    MeetingGuest.objects.update_or_create(meeting=obj,membership=member,defaults={'expires_at':obj.ends_at+timezone.timedelta(days=1),'private':request.POST.get('private')=='on'})
    AuditEvent.objects.create(actor=request.user,action='meeting.guest',object_id=str(obj.pk),metadata={'membership':str(member.pk),'private':request.POST.get('private')=='on'})
    return redirect('meeting_detail',meeting_id=meeting_id)
