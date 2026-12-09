from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.urls import resolve
from django.utils import timezone
from django.utils.formats import date_format

from .meeting_views import index


def row(title, state, starts_at):
    return SimpleNamespace(
        pk=uuid4(), title=title, state=state, starts_at=starts_at,
        committee=SimpleNamespace(name="Hauptausschuss"), location="Rathaus", version=3,
    )


@override_settings(SERVER_ROLE="internal")
class MeetingWorklistUITests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.context = SimpleNamespace(
            organization=SimpleNamespace(name="Musterstadt"),
            role="clerk", get_role_display=lambda: "Sitzungsdienst",
        )

    def render_page(self, params, meetings, allowed=None):
        request = self.factory.get("/sitzungen/", params)
        request.user = SimpleNamespace(is_authenticated=True, username="clerk", first_name="Alex")
        request.resolver_match = resolve("/sitzungen/")
        request.session = {}
        request._messages = []
        with (
            patch("core.meeting_views.active_context", return_value=self.context),
            patch("core.shell.active_context", return_value=self.context),
            patch("core.meeting_views.meeting_access", side_effect=lambda ctx, action, item: allowed is None or item in allowed),
            patch("core.meeting_views.Meeting.objects.filter") as queryset,
        ):
            queryset.return_value.select_related.return_value = meetings
            return index(request)

    def test_filter_only_uses_permitted_meetings(self):
        future = timezone.now() + timedelta(days=3)
        past = timezone.now() - timedelta(days=10)
        permitted = row("Sitzung Bauausschuss", "invited", future)
        wrong_state = row("Verwaltungsrunde", "preparation", past)
        denied = row("Vertrauliches Gremium", "invited", future)
        response = self.render_page({"q": "Sitzung", "state": "invited"}, [permitted, wrong_state, denied], [permitted, wrong_state])
        html = response.content.decode("utf-8")
        self.assertContains(response, "Sitzung Bauausschuss")
        self.assertContains(response, "Eingeladen")
        self.assertNotIn("Vertrauliches Gremium", html)
        self.assertNotIn("Verwaltungsrunde", html)
        self.assertIn('value="invited" selected', html)
        self.assertIn("2</strong><span>Zugängliche Sitzungen", html)

    def test_unknown_state_does_not_hide_authorized_results(self):
        meeting = row("Sitzung Ortsbeirat", "finished", timezone.now() - timedelta(days=30))
        response = self.render_page({"state": "unknown"}, [meeting])
        self.assertContains(response, "Sitzung Ortsbeirat")
        self.assertNotContains(response, "Filter aktiv")

    def test_without_context_denied(self):
        request = self.factory.get("/sitzungen/")
        request.user = SimpleNamespace(is_authenticated=True)
        with patch("core.meeting_views.active_context", return_value=None):
            with self.assertRaises(PermissionDenied):
                index(request)

    @override_settings(SERVER_ROLE="protected")
    def test_protected_server_does_not_offer_planning(self):
        meeting = row("Sitzung Rat", "invited", timezone.now() + timedelta(days=1))
        request = self.factory.get("/sitzungen/")
        request.user = SimpleNamespace(is_authenticated=True, username="clerk")
        with (
            patch("core.meeting_views.active_context", return_value=self.context),
            patch("core.meeting_views.meeting_access", return_value=True),
            patch("core.meeting_views.Meeting.objects.filter") as queryset,
            patch("core.meeting_views.render") as rendered,
        ):
            queryset.return_value.select_related.return_value = [meeting]
            index(request)
            self.assertFalse(rendered.call_args.args[2]["can_plan"])

    def test_search_handles_meeting_without_location(self):
        meeting = row("Ortsgemeinderat", "invited", timezone.now() + timedelta(days=2))
        meeting.location = None
        response = self.render_page({"q": "Ortsgemeinderat"}, [meeting])
        self.assertContains(response, "Ortsgemeinderat")
        self.assertContains(response, "1 Termin angezeigt")

    def test_upcoming_date_is_exposed_and_calendar_day_is_marked_in_rows(self):
        starts = timezone.now() + timedelta(days=2)
        meeting = row("Sitzung Verwaltungsrat", "invited", starts)
        local_day = date_format(timezone.localtime(starts), "Y-m-d")
        response = self.render_page({}, [meeting])
        for kind in ("upcoming-date", "meeting-date"):
            self.assertContains(response, f'<time class="{kind}" datetime="{local_day}">')
        self.assertNotContains(response, 'class="upcoming-date" aria-hidden')
        self.assertContains(response, "1 Termin angezeigt")

    def test_empty_worklist_offers_only_one_primary_planning_action(self):
        response = self.render_page({}, [])
        self.assertContains(response, "Neue Sitzung planen", count=1)
        self.assertNotContains(response, ">Sitzung planen</a>")
        self.assertContains(response, "0 Termine angezeigt")
