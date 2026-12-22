from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import resolve
from django.utils import timezone
from django.utils.formats import date_format

from .meeting_views import index
from .models import Meeting
from .test_meetings import MeetingFixture


def row(title, state, starts_at):
    return SimpleNamespace(
        pk=uuid4(), title=title, state=state, starts_at=starts_at,
        committee=SimpleNamespace(name="Hauptausschuss"), location="Rathaus", version=3, paused=False,
        focus_priority=0 if state == "live" else 1 if starts_at >= timezone.now() and state != "finished" else 2,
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
            queryset.return_value.select_related.return_value.annotate.return_value = meetings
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

    def test_filter_and_both_reset_paths_focus_the_results_heading(self):
        meeting = row("Sitzung Ortsbeirat", "invited", timezone.now() + timedelta(days=2))
        response = self.render_page({"q": "Ohne Treffer", "state": "invited"}, [meeting])
        self.assertContains(response, 'action="/sitzungen/#meetings-title"')
        self.assertContains(response, '<h2 id="meetings-title" tabindex="-1">Sitzungen im Überblick</h2>')
        self.assertContains(response, 'href="/sitzungen/#meetings-title"', count=2)
        self.assertContains(response, "0 Termine angezeigt")
        self.assertContains(response, 'name="q" maxlength="100" value="Ohne Treffer"')
        self.assertContains(response, 'value="invited" selected')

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
            queryset.return_value.select_related.return_value.annotate.return_value = [meeting]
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

    def test_calendar_prioritizes_running_meeting_and_counts_only_upcoming(self):
        now = timezone.now()
        active = row("Laufende Sitzung der eigenen Körperschaft", "live", now - timedelta(hours=4))
        active.paused = True
        future = row("Künftiger Sitzungstermin", "invited", now + timedelta(days=4))
        finished = row("Bereits beendet trotz späterem Plantermin", "finished", now + timedelta(days=1))
        denied = row("Gesperrte laufende Sitzung", "live", now - timedelta(hours=1))
        response = self.render_page({}, [future, finished, denied, active], [future, finished, active])
        html = response.content.decode("utf-8")
        self.assertIn(f'id="upcoming-heading"><a href="/sitzungen/{active.pk}/"', html)
        self.assertContains(response, "Sitzung läuft · pausiert")
        self.assertContains(response, "1</strong><span>Kommende Termine")
        self.assertNotContains(response, denied.title)
        self.assertLess(html.index(active.title, html.index('id="meetings-title"')),
                        html.index(future.title))

    def test_finished_future_date_is_not_the_next_calendar_meeting(self):
        now = timezone.now()
        finished = row("Bereits beendete Sitzung", "finished", now + timedelta(days=1))
        future = row("Tatsächlich nächster Termin", "invited", now + timedelta(days=5))
        response = self.render_page({}, [finished, future])
        self.assertContains(response, f'id="upcoming-heading"><a href="/sitzungen/{future.pk}/"')
        self.assertContains(response, "1</strong><span>Kommende Termine")
        no_upcoming = self.render_page({}, [finished])
        self.assertNotContains(no_upcoming, 'id="upcoming-heading"')
        self.assertContains(no_upcoming, finished.title)


@override_settings(SERVER_ROLE="internal")
class MeetingWorklistFocusTests(MeetingFixture, TestCase):
    def test_calendar_retains_search_and_status_on_direct_return(self):
        from html.parser import HTMLParser
        from urllib.parse import parse_qs, urlsplit
        from django.urls import reverse

        class Links(HTMLParser):
            def __init__(self, response):
                super().__init__()
                self.urls = []
                self.feed(response.content.decode())

            def handle_starttag(self, tag, attrs):
                if tag == "a":
                    self.urls.append(dict(attrs).get("href", ""))

        start = timezone.now() + timedelta(days=2)
        Meeting.objects.filter(pk=self.meeting.pk).update(title="Rat & Bürger", state="invited",
                                                         starts_at=start, ends_at=start + timedelta(hours=1))
        calendar = reverse("meetings")
        detail = reverse("meeting_detail", args=[self.meeting.pk])
        results = self.client.get(calendar, {"q": " Rat & Bürger ", "state": "invited", "next": "https://example.invalid/"})
        links = [url for url in Links(results).urls if urlsplit(url).path == detail]
        self.assertEqual(len(links), 2)  # One link in the next-meeting panel and one in the result row.
        self.assertTrue(all(parse_qs(urlsplit(url).query) ==
                            {"from_list": ["1"], "q": ["Rat & Bürger"], "state": ["invited"]} for url in links))
        item = self.client.get(links[0])
        back = next(url for url in Links(item).urls if urlsplit(url).fragment == "meetings-title")
        self.assertEqual(urlsplit(back).path, calendar)
        self.assertEqual(parse_qs(urlsplit(back).query), {"q": ["Rat & Bürger"], "state": ["invited"]})
        self.assertContains(self.client.get(back), 'value="invited" selected')
        self.assertNotContains(self.client.get(detail, {"q": "Rat", "state": "invited"}), "meetings-title")
        invalid = self.client.get(detail, {"from_list": "1", "state": "invalid", "next": "https://example.invalid"})
        self.assertNotContains(invalid, "example.invalid")
        self.assertNotContains(invalid, "meetings-title")

    def test_calendar_reuses_read_only_focus_priority_from_database(self):
        def set_state(state, hours, paused=False):
            start = timezone.now() + timedelta(hours=hours)
            Meeting.objects.filter(pk=self.meeting.pk).update(
                state=state, paused=paused, starts_at=start, ends_at=start + timedelta(hours=1),
            )
            return self.client.get("/sitzungen/")

        active = set_state("live", -3, paused=True)
        self.assertContains(active, "Laufende Sitzung")
        self.assertContains(active, "Sitzung läuft · pausiert")
        self.assertContains(active, "0</strong><span>Kommende Termine")
        finished = set_state("finished", 10)
        self.assertNotContains(finished, 'id="upcoming-heading"')
        self.assertContains(finished, "0</strong><span>Kommende Termine")
        self.assertContains(finished, self.meeting.title)
        invited = set_state("invited", 10)
        self.assertContains(invited, "Ihr nächster zugänglicher Termin")
        self.assertContains(invited, "1</strong><span>Kommende Termine")
