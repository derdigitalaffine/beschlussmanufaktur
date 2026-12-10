"""One read-only meeting priority for the dashboard and personal workspace."""
from django.db.models import Case, Q, When
from django.utils import timezone

LIVE = 0
UPCOMING = 1
INACTIVE = 2


def priority():
    # A live meeting remains live past its planned end (and while paused).
    upcoming = Q(starts_at__gte=timezone.now()) & ~Q(state="finished")
    return Case(When(state="live", then=LIVE), When(upcoming, then=UPCOMING), default=INACTIVE)
