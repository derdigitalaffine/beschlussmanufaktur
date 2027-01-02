"""Kleine, ausschließlich lesende Prioritäten für den heutigen Arbeitskontext.

Die Widgets berechnen keine Fachrechte und geben keine Nutzeraufgaben über
Organisationsgrenzen hinweg aus: bestehende Service-Prüfungen entscheiden.
"""
from datetime import date
from heapq import nsmallest

from django.conf import settings
from django.utils import timezone

from . import meeting_focus
from .meetings_service import meeting_access
from .models import Decision, Meeting


def today_tasks(context, user):
    """Laufende oder nächste zugängliche Sitzung und bis zu vier eigene Beschlüsse liefern."""
    result = {"today_next_meeting": None, "today_decisions": [], "today_open_count": 0}
    if context is None or settings.SERVER_ROLE == "public":
        return result

    # Leserechte gelten unverändert für jede einzelne Sitzung.
    meetings = (
        Meeting.objects.filter(organization=context.organization)
        .select_related("committee")
        .annotate(focus_priority=meeting_focus.priority())
        .filter(focus_priority__lt=meeting_focus.INACTIVE)
        .order_by("focus_priority", "starts_at", "pk")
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

    def readable():
        # Count every readable task, even when it cannot enter the four-row preview.
        for decision in candidates.iterator(chunk_size=100):
            if not access(context, decision):
                continue
            decision.overdue = bool(decision.due_on and decision.due_on < today)
            result["today_open_count"] += 1
            yield decision

    # Keep only the best four rows instead of retaining and sorting all candidates.
    result["today_decisions"] = nsmallest(4, readable(), key=lambda obj: (
        not obj.overdue, obj.due_on is None, obj.due_on or date.max, str(obj.pk)
    ))
    return result
