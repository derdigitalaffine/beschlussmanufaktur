from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied,ValidationError
from django.http import HttpResponse,Http404
from django.shortcuts import get_object_or_404,redirect
from django.utils import timezone
from django.views.decorators.http import require_GET,require_POST
from .models import MeetingInvitation,InvitationDelivery,ReplicaAsset
from .permissions import active_context
from .meetings_service import meeting_access, personal_invitation_deliveries
from .invitation_packets import packet,calendar,letter_pdf

@login_required
@require_GET
def download(request,invitation_id,format):
    invitation=get_object_or_404(MeetingInvitation.objects.select_related('meeting'),pk=invitation_id)
    context=active_context(request)
    if not meeting_access(context,'export',invitation.meeting):raise PermissionDenied
    delivery=InvitationDelivery.objects.filter(invitation=invitation,user=request.user).first()
    if delivery:
        if str(context.pk)!=delivery.snapshot.get('context_id'):raise PermissionDenied('Bitte den in der Einladung ausgewählten Arbeitskontext verwenden.')
        data=delivery.snapshot
    elif meeting_access(context,'plan',invitation.meeting):data=invitation.snapshot
    else:raise PermissionDenied
    if format=='anschreiben':
        if not data.get("letter"):
            raise Http404
        binary=letter_pdf(data);mime='application/pdf'
    elif format=='ics':binary=calendar(data,revision=invitation.revision);mime='text/calendar; charset=utf-8'
    elif format=='pdf':
        if settings.SERVER_ROLE=='protected':
            from .models import ExternalDocument
            for item in data['items']:
                if item.get('template'):
                    doc=get_object_or_404(ExternalDocument,pk=item['template']['id'])
                    if 'export' not in doc.permissions.get(str(context.pk),[]):raise PermissionDenied
            def loader(meta):return bytes(get_object_or_404(ReplicaAsset,pk=meta['id'],digest=meta['digest']).data)
            binary=packet(data,asset_loader=loader)
        else:binary=packet(data,context)
        mime='application/pdf'
    else:raise Http404
    suffix='-anschreiben.pdf' if format=='anschreiben' else f'.{format}'
    response=HttpResponse(binary,content_type=mime);response['Content-Disposition']=f'attachment; filename="sitzung-{invitation.meeting_id}-r{invitation.revision}{suffix}"';return response

@login_required
@require_POST
def seen(request,delivery_id):
    context = active_context(request)
    deliveries = personal_invitation_deliveries(context, request.user)
    delivery = get_object_or_404(deliveries.select_related('invitation__meeting'), pk=delivery_id)
    if not meeting_access(context, 'read', delivery.invitation.meeting):
        raise PermissionDenied
    # Repeated POSTs leave the first technical acknowledgement intact.
    deliveries.filter(pk=delivery.pk, seen_at__isnull=True).update(seen_at=timezone.now())
    return redirect('meeting_detail', meeting_id=delivery.invitation.meeting_id)
