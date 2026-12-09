"""Kleine, ausschließlich lesende Prioritäten für den heutigen Arbeitskontext.

Die Widgets berechnen keine Fachrechte und geben keine Nutzeraufgaben über
Organisationsgrenzen hinweg aus: bestehende Service-Prüfungen entscheiden.
"""
from datetime import date

from django.conf import settings
from django.db.models import Case, Q, When
from django.utils import timezone

from .meetings_service import meeting_access
from .models import Decision, Meeting


def today_tasks(context, user):
    """Laufende oder nächste zugängliche Sitzung und bis zu vier eigene Beschlüsse liefern."""
    result = {"today_next_meeting": None, "today_decisions": [], "today_open_count": 0}
    if context is None or settings.SERVER_ROLE == "public":
        return result

    # Fachstatus, nicht geplantes Ende: laufende Sitzungen können länger dauern.
    # Leserechte gelten danach unverändert für jede einzelne Sitzung.
    upcoming = Q(starts_at__gte=timezone.now()) & ~Q(state="finished")
    meetings = (
        Meeting.objects.filter(Q(state="live") | upcoming, organization=context.organization)
        .select_related("committee")
        .order_by(Case(When(state="live", then=0), default=1), "starts_at", "pk")
    )
    for meeting in meetings.iterator(chunk_size=100):
        if meeting_access(context, "read", meeting):
            result["today_next_meeting"] = meeting
            break

    if settings.SERVER_ROLE != "internal":
        return result

    from .decision_views import access

    # Vorfilter reduziert die Leselast; entscheidend ist weiterhin die Fachzugriffsprüfung.
    candidates = (
        Decision.objects.filter(
            vote__meeting__organization=context.organization, responsible=user,
        )
        .exclude(status__in=("closed", "not_required"))
        .select_related("vote__meeting", "vote__item", "responsible")
    )
    today = timezone.localdate()
    readable = []
    for decision in candidates.iterator(chunk_size=100):
        if not access(context, decision):
            continue
        decision.overdue = bool(decision.due_on and decision.due_on < today)
        readable.append(decision)
    readable.sort(key=lambda obj: (
        not obj.overdue, obj.due_on is None, obj.due_on or date.max, str(obj.pk)
    ))
    result["today_decisions"] = readable[:4]
    result["today_open_count"] = len(readable)
    return result
