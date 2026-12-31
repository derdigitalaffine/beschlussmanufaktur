"""Read-only queries over the positive public projection."""
import re
import uuid
from collections import Counter
from datetime import UTC, date
from itertools import groupby
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlencode
from heapq import nsmallest
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import DateTimeField, Func, Q
from django.db.models.fields.json import KeyTextTransform
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from django.utils.text import Truncator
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


def _filter_date(raw):
    try:
        return parse_date(raw)
    except (TypeError, ValueError, OverflowError):
        return None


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
        days = {key: _filter_date(params[key]) for key in ("von", "bis") if params.get(key)}
        if None in days.values():
            return records.none()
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
    record.public_time_zone_label = ""
    if record.kind == "meeting" and isinstance(record.metadata, dict):
        local = _public_local_start(record.metadata)
        record.public_starts_at = local
        if local is not None and local.utcoffset() != local.replace(fold=1 - local.fold).utcoffset():
            # A local time derived from UTC is never in the skipped spring hour.
            # Only repeated wall-clock times need their actual offset shown.
            record.public_time_zone_label = "UTC" + local.isoformat(timespec="minutes")[16:]
        location = record.metadata.get("location")
        if record.public_starts_at and isinstance(location, str):
            record.public_location = location.strip()
    return record


_SEARCH_KIND_OPTIONS = (
    ("meeting", "Sitzungen"), ("template", "Vorlagen"), ("minutes", "Niederschriften"),
)
_SEARCH_RETURN_FOCUS = "zum_treffer"
_ADVANCED_FILTERS = ("organisation", "gremium", "von", "bis")


def _search_return_params(params, page=None):
    """Navigation only: copy no destinations, unpublished metadata, or new filters."""
    state = {}
    q = params.get("q", "").strip()[:200]
    if q:
        state["q"] = q
    kind = params.get("art", "")
    if kind in _RECORD_KIND_LABELS:
        state["art"] = kind
    for key in ("organisation", "gremium"):
        raw = params.get(key, "")
        if len(raw) != 36:
            continue
        try:
            state[key] = str(uuid.UUID(raw))
        except ValueError:
            continue
    for key in ("von", "bis"):
        raw = params.get(key, "")
        # Preserve the date already accepted by search, including compact ISO dates.
        day = _filter_date(raw) if 0 < len(raw) <= 10 else None
        if day:
            state[key] = day.isoformat()
    raw_page = str(page if page is not None else params.get("page", ""))
    if 1 <= len(raw_page) <= 9 and raw_page.isascii() and raw_page.isdecimal() and int(raw_page) > 1:
        state["page"] = int(raw_page)
    return state


def _search_return_url(request, record):
    if "zur_suche" not in request.GET:
        return ""
    packed = request.GET["zur_suche"]
    if len(packed) > 3600:
        return ""
    try:
        submitted = dict(parse_qsl(packed, max_num_fields=7))
    except ValueError:
        return ""
    state = _search_return_params(submitted)
    # The focus hint is never used to select or disclose a record in the index.
    state[_SEARCH_RETURN_FOCUS] = str(record.pk)
    return reverse("home") + "?" + urlencode(state) + "#public-search-return"


def _search_display(params, organizations, committees):
    """Describe only submitted choices and the already scoped directory."""
    filters = params.copy()
    organization_titles = {str(o.pk): o.title for o in organizations}
    title_counts = Counter(o.title for o in committees)
    # Only distinguish duplicate visible names with an already present public
    # organization title; absent directory information must not be inferred.
    committee_labels = {}
    for committee in committees:
        title = committee.title
        organization_title = organization_titles.get(str(committee.organization_id))
        if title_counts[title] > 1 and organization_title:
            title = f"{title} · {organization_title}"
        committee_labels[str(committee.pk)] = title
    choices = {"organisation": organization_titles, "gremium": committee_labels}
    labels = {"q": "Suchbegriff", "art": "Dokumentart", "organisation": "Körperschaft",
              "gremium": "Gremium", "von": "Sitzungsdatum von", "bis": "Sitzungsdatum bis"}
    unavailable = set()
    active = []
    invalid_dates = set()
    for key, label in labels.items():
        raw = params.get(key, "")
        if key == "q":
            raw = raw.strip()[:200]
            filters[key] = raw
        if not raw:
            continue
        if key in choices:
            try:
                filters[key] = str(uuid.UUID(raw))
            except (TypeError, ValueError):
                pass
            value = choices[key].get(filters[key])
            if value is None:
                unavailable.add(key)
                value = "Auswahl nicht verfügbar"
        elif key in ("von", "bis"):
            day = _filter_date(raw)
            if day is not None:
                filters[key] = day.isoformat()
            else:
                invalid_dates.add(key)
            value = day.strftime("%d.%m.%Y") if day is not None else "Ungültiges Datum"
        elif key == "art":
            value = _RECORD_KIND_LABELS.get(raw, "Unbekannte Dokumentart")
            if raw not in _RECORD_KIND_LABELS:
                unavailable.add(key)
        else:
            value = raw
        remaining = params.copy()
        remaining.pop("page", None)
        remaining.pop(key, None)
        query = remaining.urlencode()
        active.append({"label": label, "value": value, "href": "?" + query if query else "/"})

    lower, upper = (_filter_date(params[key]) if params.get(key) else None for key in ("von", "bis"))
    reversed_range = lower is not None and upper is not None and lower > upper
    kind = params.get("art", "")
    kind_options = list(_SEARCH_KIND_OPTIONS)
    if kind and all(kind != value for value, _ in kind_options):
        kind_options.append((kind, _RECORD_KIND_LABELS.get(kind, "Unbekannte Dokumentart")))
    meeting_filter_note = (kind in _RECORD_KIND_LABELS and kind != "meeting"
                           and any(params.get(key) for key in ("gremium", "von", "bis")))
    meeting_filter_reset_url = ""
    if meeting_filter_note:
        keep = {key: filters.get(key) for key in ("q", "art", "organisation") if filters.get(key)}
        meeting_filter_reset_url = reverse("home") + "?" + urlencode(keep) + "#public-results-heading"
    return {
        "filters": filters, "active_filters": active, "kind_options": kind_options,
        "unavailable_filters": unavailable, "reversed_range": reversed_range,
        "committee_options": list(committee_labels.items()),
        "invalid_dates": invalid_dates,
        "invalid_date_target": "public-from" if "von" in invalid_dates else "public-to",
        "advanced_active": any(params.get(key) for key in _ADVANCED_FILTERS),
        "meeting_filter_note": meeting_filter_note,
        "meeting_filter_reset_url": meeting_filter_reset_url,
    }


def _next_public_meetings(records, now):
    """Use only dated meetings in the already host-scoped public projection."""
    def future():
        meetings = records.filter(kind="meeting").only("id", "kind", "title", "metadata").order_by()
        for record in meetings.iterator(chunk_size=200):
            start = _public_instant(record.metadata, "starts_at")
            end = _public_instant(record.metadata, "ends_at")
            if start is not None and end is not None and end > start and start >= now:
                yield start.astimezone(UTC), record.pk, record

    selected = nsmallest(5, future(), key=lambda row: row[:2])
    return [_with_public_display(record) for _, _, record in selected]


def _adjacent_month(month, offset):
    year, m = divmod(month.year * 12 + month.month - 1 + offset, 12)
    return date(year, m + 1, 1) if 1 <= year <= 9999 else None


def _calendar_month_input(raw):
    month = _filter_date(f"{raw}-01") if len(raw) == 7 else None
    return month if month is not None and month.isoformat()[:7] == raw else None


def _calendar_return_url(request, record):
    month = _calendar_month_input(request.GET.get("kalendermonat", ""))
    if month is None or record.kind != "meeting" or record.public_starts_at is None:
        return ""
    org = request.GET.get("kalenderorganisation", "")
    if org and org != str(record.organization_id):
        return ""
    params = {"monat": month.isoformat()[:7]}
    if org:
        params["organisation"] = org
    day = record.public_starts_at.date()
    anchor = f"public-day-{day.isoformat()}" if day.replace(day=1) == month else "public-month-heading"
    return reverse("public_calendar_month") + "?" + urlencode(params) + "#" + anchor


@require_GET
def calendar_month(request):
    """Day groups in portal-local time, using only existing public records."""
    records = _portal_records(request)
    today = timezone.localdate()
    raw_month = request.GET.get("monat", "")
    month = _calendar_month_input(raw_month)
    invalid_month = bool(raw_month and month is None)
    if month is None or invalid_month:
        month = today.replace(day=1)
    organizations = list(records.filter(kind="organization").only("id", "title").order_by("title", "id"))
    org = request.GET.get("organisation", "")
    unavailable = bool(org and org not in {str(o.pk) for o in organizations})
    meetings = records.filter(kind="meeting").only("id", "kind", "title", "metadata").order_by()
    if org and not unavailable:
        meetings = meetings.filter(organization_id=org)
    selected = []
    if not unavailable and not invalid_month:
        for record in meetings.iterator(chunk_size=200):
            start = _public_instant(record.metadata, "starts_at")
            end = _public_instant(record.metadata, "ends_at")
            if start is None or end is None or end <= start:
                continue
            record = _with_public_display(record)
            local = record.public_starts_at
            if local and (local.year, local.month) == (month.year, month.month):
                selected.append((local.date(), start, record.pk, record))
    selected.sort(key=lambda entry: entry[:3])
    groups = [
        {"day": day, "records": [entry[3] for entry in collection]}
        for day, collection in groupby(selected, key=lambda e: e[0])
    ]
    def month_link(target):
        if target is None:
            return ""
        params = {"monat": target.isoformat()[:7]}
        if org and not unavailable:
            params["organisation"] = org
        return reverse("public_calendar_month") + "?" + urlencode(params)
    return_params = {"kalendermonat": month.isoformat()[:7]}
    if org and not unavailable:
        return_params["kalenderorganisation"] = org
    return render(request, "public_calendar.html", {
        "month": month, "month_input": month.isoformat()[:7], "groups": groups,
        "calendar_return_query": urlencode(return_params),
        "previous": month_link(_adjacent_month(month, -1)),
        "following": month_link(_adjacent_month(month, 1)),
        "today_url": month_link(today),
        "organizations": organizations, "organization": org if not unavailable else "",
        "unavailable": unavailable, "invalid_month": invalid_month,
    })


class _ExcerptText(HTMLParser):
    _BREAKS = frozenset({"p", "br", "li", "hr", "pre", "blockquote", "th", "td",
                         "h1", "h2", "h3", "h4", "h5", "h6"})

    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)

    def handle_starttag(self, tag, attrs):
        if tag in self._BREAKS:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in self._BREAKS:
            self.parts.append(" ")


def _public_excerpt(markdown):
    """Plain text from a bounded prefix of an already selected public record."""
    prefix = markdown[:2400]
    # Avoid exposing the raw tail of a Markdown construct on the cut line if
    # at least half the input budget can be used without that line.
    if len(prefix) < len(markdown):
        boundary = prefix.rfind("\n")
        if boundary >= 1200:
            prefix = prefix[:boundary]
    text = _render_to_excerpt_text(prefix)
    if not text:
        return ""
    if len(prefix) < len(markdown) and len(text) < 240:
        return text + "…"
    return Truncator(text).chars(240)


def _render_to_excerpt_text(markdown):
    parser = _ExcerptText()
    parser.feed(render_markdown(markdown))
    parser.close()
    return " ".join("".join(parser.parts).split())


def _public_match_excerpt(markdown, query, *, reserve_chars=None):
    """Match only the readable text of an already selected, bounded record."""
    term = " ".join(query.split())
    if not term or len(markdown) > 12_000:
        return ""
    literal = re.compile(re.escape(term), flags=re.IGNORECASE)
    if not literal.search(markdown):
        return ""
    if reserve_chars is not None and not reserve_chars(len(markdown)):
        return ""
    text = _render_to_excerpt_text(markdown)
    match = literal.search(text)
    if not match:
        return ""
    if len(text) <= 240:
        return text
    # Retain the whole matching phrase; the two markers are part of the bound.
    content_limit = 238
    start = max(0, min(match.start() - (content_limit - len(match.group())) // 2, len(text) - content_limit))
    if start and text[start - 1] != " ":
        next_space = text.find(" ", start, match.start())
        if next_space >= 0:
            start = next_space + 1
    end = min(len(text), start + content_limit)
    if end < len(text) and text[end] != " ":
        last_space = text.rfind(" ", match.end(), end)
        if last_space >= 0:
            end = last_space
    return ("…" if start else "") + text[start:end] + ("…" if end < len(text) else "")


def _add_search_excerpts(records, query):
    # The per-record cap alone can still render 240,000 characters for a page.
    # Spend only when a raw literal hit would require rendering. Fall back to
    # the usual labelled text opening without changing selection or order.
    remaining_chars = 24_000

    def reserve_chars(size):
        nonlocal remaining_chars
        if size > remaining_chars:
            return False
        remaining_chars -= size
        return True

    for record in records:
        record.match_excerpt = _public_match_excerpt(record.body, query, reserve_chars=reserve_chars)
        record.search_excerpt = record.match_excerpt or _public_excerpt(record.body)


def _sqlite_search_start(raw):
    instant = _public_instant({"starts_at": raw}, "starts_at")
    return instant.isoformat(timespec="microseconds") if instant else None


class _SearchStart(Func):
    # Keep invalid legacy values after valid instants.
    output_field = DateTimeField()

    def as_sqlite(self, compiler, connection, **extra_context):
        connection.connection.create_function(
            "bm_search_start", 1, _sqlite_search_start, deterministic=True,
        )
        return self.as_sql(compiler, connection, function="bm_search_start")

    def as_postgresql(self, compiler, connection, **extra_context):
        value, params = compiler.compile(self.source_expressions[0])
        # PostgreSQL 17 accepts offsetless timestamps and relative dates too.
        pattern = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}(:[0-9]{2}([.][0-9]+)?)?(Z|[+-][0-9]{2}:?[0-9]{2})$"
        sql = (
            f"CASE WHEN {value} ~ %s AND pg_input_is_valid({value}, 'timestamptz') "
            f"THEN ({value})::timestamptz END"
        )
        return sql, [*params, pattern, *params, *params]


@require_GET
def index(request):
    records = _portal_records(request)
    term = request.GET.get("q", "").strip()[:200]
    show_upcoming = not term and not any(request.GET.get(key) for key in ("art", *_ADVANCED_FILTERS, "page"))
    start = _SearchStart(KeyTextTransform("starts_at", "metadata"))
    hits = _filtered_records(records, request.GET).order_by(
        "kind", start.asc(nulls_last=True), "title", "id",
    )
    page = Paginator(hits, 20).get_page(request.GET.get("page"))
    page.object_list = [_with_public_display(record) for record in page]
    _add_search_excerpts(page.object_list, term)
    search_params = request.GET.copy()
    target = search_params.pop(_SEARCH_RETURN_FOCUS, [])
    focus_record = next(
        (record.pk for record in page if len(target) == 1 and str(record.pk) == target[0]), None,
    )
    query = search_params.copy()
    query.pop("page", None)
    # Options are navigation, not search hits. If tied to result filters, a
    # search with art=meeting (or a date) removes every organization/committee.
    directories = records.only("id", "title", "organization_id").order_by("title", "id")
    organizations = list(directories.filter(kind="organization"))
    committees = list(directories.filter(kind="committee"))
    return render(request, "public.html", {
        "page": page, "query_string": query.urlencode(),
        "search_return_record": focus_record, "search_return_fallback": bool(target) and focus_record is None,
        "result_return_query": urlencode({"zur_suche": urlencode(_search_return_params(search_params, page.number))}),
        "organizations": organizations, "committees": committees,
        "show_upcoming": show_upcoming,
        "upcoming_meetings": _next_public_meetings(records, timezone.now()) if show_upcoming else (),
        **_search_display(search_params, organizations, committees),
    })


@require_GET
def detail(request,record_id):
    obj = _with_public_display(get_object_or_404(selection(request), pk=record_id))
    return render(request, 'public_detail.html', {
        'record': obj, 'body': render_markdown(obj.body),
        'search_return_url': _search_return_url(request, obj),
        'calendar_return_url': _calendar_return_url(request, obj),
    })

_ICS_EVENT_LIMIT = 1000
_ICS_CANDIDATE_LIMIT = 5000


@require_GET
def calendar_feed(request):
    from .invitation_packets import calendar

    events = []
    emitted = 0
    # Invalid legacy timestamps do not use up event slots. Bound how many
    # matching projections we inspect even if most cannot be exported.
    candidates = selection(request).filter(kind="meeting").only("id", "title", "metadata")
    for obj in candidates[:_ICS_CANDIDATE_LIMIT].iterator(chunk_size=250):
        starts_at = _public_instant(obj.metadata, "starts_at")
        ends_at = _public_instant(obj.metadata, "ends_at")
        if starts_at is None or ends_at is None or ends_at <= starts_at:
            continue
        location = obj.metadata.get("location")
        # Never let legacy metadata override the record title or calendar identity.
        event = {"id": str(obj.pk), "title": obj.title, "starts_at": starts_at.isoformat(),
                 "ends_at": ends_at.isoformat(), "location": location if isinstance(location, str) else ""}
        events.extend(calendar(event).decode().split("\r\n")[3:-2])
        emitted += 1
        if emitted == _ICS_EVENT_LIMIT:
            break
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
