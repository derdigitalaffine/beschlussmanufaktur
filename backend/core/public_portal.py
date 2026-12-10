"""Read-only queries over the positive public projection."""
import uuid
from datetime import UTC
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from django.views.decorators.http import require_GET
from .models import PublicRecord
from .templates_service import render_markdown

def validate_metadata(value, kind):
    if kind=='person':
        import base64,io
        from PIL import Image
        allowed={'name','function','faction','starts_on','ends_on','contact','photo'}
        if not isinstance(value,dict) or set(value)-allowed:raise ValidationError('Unzulässige Personendaten.')
        for k,v in value.items():
            if v is not None and (not isinstance(v,str) or len(v)>(500000 if k=='photo' else 300)):raise ValidationError('Ungültiges Personenfeld.')
        if value.get('photo'):
            try:
                raw=base64.b64decode(value['photo'],validate=True)
                with Image.open(io.BytesIO(raw)) as image:
                    if image.format!='JPEG' or image.width>600 or image.height>600:raise ValueError
                    image.verify()
            except (ValueError,OSError):raise ValidationError('Ungültiges öffentliches Foto.')
        return

    if not isinstance(value,dict) or set(value)-{'starts_at','ends_at','location','committee_id'}:raise ValidationError('Unzulässige öffentliche Metadaten.')
    if value and (kind!='meeting' or set(value)!={'starts_at','ends_at','location','committee_id'}):raise ValidationError('Unvollständige Terminmetadaten.')
    if value:
        try:
            start,end=parse_datetime(value['starts_at']),parse_datetime(value['ends_at']);uuid.UUID(value['committee_id'])
            if not start or not end or start.utcoffset() is None or end.utcoffset() is None or end<=start:raise ValueError
            if not isinstance(value['location'],str) or len(value['location'])>1000:raise ValueError
        except (TypeError,ValueError):raise ValidationError('Ungültige Terminmetadaten.')

def _portal_records(request):
    """The public projection, limited to the configured host before any UI filters."""
    from .portal_configuration import for_request
    portal = for_request(request)
    records = PublicRecord.objects.all()
    return records.filter(organization_id__in=portal.organizations) if portal else records


def _filtered_records(records, params):
    query=params.get('q','').strip()[:200]
    if query:records=records.filter(Q(title__icontains=query)|Q(body__icontains=query))
    for key,field in [('organisation','organization_id'),('gremium','metadata__committee_id')]:
        if params.get(key):
            try:value=str(uuid.UUID(params[key]))
            except (ValueError,TypeError):return records.none()
            records=records.filter(**{field:value})
    kind=params.get('art','')
    if kind:records=records.filter(kind=kind) if kind in ('meeting','template','minutes','committee','organization','person') else records.none()
    if params.get("von") or params.get("bis"):
        days = {}
        for key in ("von", "bis"):
            if value := params.get(key):
                try:
                    day = parse_date(value)
                except (TypeError, ValueError, OverflowError):
                    day = None
                if day is None:
                    return records.none()
                days[key] = day
        lower, upper = days.get("von"), days.get("bis")
        if lower and upper and lower > upper:
            return records.none()
        matches = []
        for obj in records.filter(kind="meeting").only("id", "metadata").iterator():
            starts_at = _public_local_start(obj.metadata)
            if starts_at is not None:
                day = starts_at.date()
                if (lower is None or day >= lower) and (upper is None or day <= upper):
                    matches.append(obj.pk)
        records = records.filter(pk__in=matches)
    return records.order_by('kind','metadata__starts_at','title','id')

def selection(request):
    return _filtered_records(_portal_records(request), request.GET)


_RECORD_KIND_LABELS = {
    "meeting": "Sitzung",
    "template": "Vorlage",
    "minutes": "Niederschrift",
    "organization": "Körperschaft",
    "committee": "Gremium",
    "person": "Person",
}


def _public_instant(metadata, key):
    """Use only the published timestamp; never guess a legacy timezone."""
    raw = metadata.get(key) if isinstance(metadata, dict) else None
    if not isinstance(raw, str):
        return None
    try:
        value = parse_datetime(raw)
        return value.astimezone(UTC) if value is not None and timezone.is_aware(value) else None
    except (ValueError, TypeError, OverflowError):
        return None


def _public_local_start(metadata):
    starts_at = _public_instant(metadata, "starts_at")
    if starts_at is not None:
        try:
            return timezone.localtime(starts_at)
        except (ValueError, OverflowError):
            pass
    return None


def _with_public_display(record):
    """Format existing published metadata only; never resolve private objects."""
    record.public_kind_label = _RECORD_KIND_LABELS.get(record.kind, "Veröffentlichung")
    record.public_starts_at = None
    record.public_location = ""
    if record.kind == "meeting" and isinstance(record.metadata, dict):
        record.public_starts_at = _public_local_start(record.metadata)
        location = record.metadata.get("location")
        if record.public_starts_at and isinstance(location, str):
            record.public_location = location.strip()
    return record


@require_GET
def index(request):
    records = _portal_records(request)
    page = Paginator(_filtered_records(records, request.GET), 20).get_page(request.GET.get("page"))
    page.object_list = [_with_public_display(record) for record in page]
    query = request.GET.copy()
    query.pop("page", None)
    # Options are navigation, not search hits. If tied to result filters, a
    # search with art=meeting (or a date) removes every organization/committee.
    directories = records.only("id", "title").order_by("title", "id")
    return render(request, "public.html", {
        "page": page, "filters": request.GET, "query_string": query.urlencode(),
        "organizations": directories.filter(kind="organization"),
        "committees": directories.filter(kind="committee"),
    })


@require_GET
def detail(request,record_id):
    obj=get_object_or_404(selection(request),pk=record_id)
    return render(request,'public_detail.html',{'record':_with_public_display(obj),'body':render_markdown(obj.body)})

@require_GET
def calendar_feed(request):
    from .invitation_packets import calendar

    events = []
    for obj in selection(request).filter(kind="meeting")[:1000]:
        starts_at = _public_instant(obj.metadata, "starts_at")
        ends_at = _public_instant(obj.metadata, "ends_at")
        if starts_at is None or ends_at is None or ends_at <= starts_at:
            continue
        location = obj.metadata.get("location")
        # Never let legacy metadata override the record title or calendar identity.
        event = {"id": str(obj.pk), "title": obj.title, "starts_at": starts_at.isoformat(),
                 "ends_at": ends_at.isoformat(), "location": location if isinstance(location, str) else ""}
        events.extend(calendar(event).decode().split("\r\n")[3:-2])
    response = HttpResponse("\r\n".join([
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Beschlussmanufaktur//Bürgerkalender//DE",
        *events, "END:VCALENDAR", "",
    ]), content_type="text/calendar; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="sitzungen.ics"'
    return response


@require_GET
def api(request):
    page=Paginator(selection(request),100).get_page(request.GET.get('page'))
    return JsonResponse({'schema':'bm-public-v1','page':page.number,'pages':page.paginator.num_pages,'total':page.paginator.count,'results':[{'id':str(o.pk),'organization_id':str(o.organization_id),'kind':o.kind,'title':o.title,'markdown':o.body,'version':o.version,'metadata':o.metadata,'url':request.build_absolute_uri('/informationen/'+str(o.pk)+'/')} for o in page]})
