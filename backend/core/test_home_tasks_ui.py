from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from .home_tasks import today_tasks
from .test_meetings import MeetingFixture


def meeting(name):
    return SimpleNamespace(
        pk=uuid4(), title=name, starts_at=timezone.now() + timedelta(days=2),
        committee=SimpleNamespace(name="Hauptausschuss"), location="Rathaus",
    )


def decision(name, due):
    return SimpleNamespace(
        pk=uuid4(), status="in_progress", due_on=due,
        vote=SimpleNamespace(item=SimpleNamespace(title=name)),
    )


@override_settings(SERVER_ROLE="internal")
class TodayTasksUITests(SimpleTestCase):
    def setUp(self):
        self.user = SimpleNamespace(pk=uuid4(), is_authenticated=True)
        self.context = SimpleNamespace(
            organization=SimpleNamespace(name="Musterstadt"), user_id=self.user.pk,
        )

    def test_no_active_context_queries_no_data(self):
        with (
            patch("core.home_tasks.Meeting.objects.filter") as meetings,
            patch("core.home_tasks.Decision.objects.filter") as decisions,
        ):
            result = today_tasks(None, self.user)
            self.assertEqual(result["today_open_count"], 0)
            self.assertIsNone(result["today_next_meeting"])
            meetings.assert_not_called()
            decisions.assert_not_called()

    def test_only_readable_meeting_and_assigned_visible_decisions(self):
        denied_meeting, allowed_meeting = meeting("Geschützt"), meeting("Öffentliches Gremium")
        denied_task = decision("Fremder Beschluss", timezone.localdate() - timedelta(days=10))
        past_task = decision("Eigene Aufgabe", timezone.localdate() - timedelta(days=3))
        future_task = decision("Zweite Aufgabe", timezone.localdate() + timedelta(days=5))
        with (
            patch("core.home_tasks.Meeting.objects.filter") as meetings,
            patch("core.home_tasks.Decision.objects.filter") as decisions,
            patch("core.home_tasks.meeting_access", side_effect=lambda ctx, action, obj: obj is allowed_meeting),
            patch("core.decision_views.access", side_effect=lambda ctx, obj: obj is not denied_task),
        ):
            meetings.return_value.select_related.return_value.annotate.return_value.filter.return_value.order_by.return_value.iterator.return_value = [
                denied_meeting, allowed_meeting,
            ]
            decisions.return_value.exclude.return_value.select_related.return_value.iterator.return_value = [
                future_task, denied_task, past_task,
            ]
            result = today_tasks(self.context, self.user)
        self.assertIs(result["today_next_meeting"], allowed_meeting)
        self.assertEqual(result["today_open_count"], 2)
        self.assertEqual([d.pk for d in result["today_decisions"]], [past_task.pk, future_task.pk])
        self.assertTrue(result["today_decisions"][0].overdue)
        self.assertFalse(result["today_decisions"][1].overdue)

    @override_settings(SERVER_ROLE="protected")
    def test_protected_server_does_not_read_internal_decision_data(self):
        item = meeting("Ratsversammlung")
        with (
            patch("core.home_tasks.Meeting.objects.filter") as meetings,
            patch("core.home_tasks.meeting_access", return_value=True),
            patch("core.home_tasks.Decision.objects.filter") as decisions,
        ):
            meetings.return_value.select_related.return_value.annotate.return_value.filter.return_value.order_by.return_value.iterator.return_value = [item]
            result = today_tasks(self.context, self.user)
        self.assertIs(result["today_next_meeting"], item)
        self.assertEqual(result["today_decisions"], [])
        decisions.assert_not_called()


@override_settings(SERVER_ROLE="internal")
class TodayOngoingMeetingTests(MeetingFixture, TestCase):
    def other_meeting(self, title, starts_at, state):
        from .models import Meeting

        return Meeting.objects.create(
            organization=self.org, committee=self.committee, title=title, starts_at=starts_at,
            ends_at=starts_at + timedelta(hours=1), location="Rathaus",
            chair=self.chair, scribe=self.clerk, created_by=self.clerk, state=state,
        )

    def test_running_meeting_precedes_future_date_and_stays_visible_during_pause(self):
        now = timezone.now()
        future = self.other_meeting("Kommende Sitzung", now + timedelta(hours=4), "invited")
        self.other_meeting("Beendete Sitzung", now + timedelta(hours=1), "finished")
        self.meeting.title = "Aktuelle Ratssitzung"
        self.meeting.starts_at, self.meeting.ends_at = now - timedelta(hours=2), now - timedelta(minutes=10)
        self.meeting.state = "live"
        self.meeting.save()

        for paused, label in ((False, "Laufende Sitzung"), (True, "Sitzung unterbrochen")):
            with self.subTest(paused=paused):
                self.meeting.paused = paused
                self.meeting.save(update_fields=["paused"])
                response = self.client.get("/")
                self.assertEqual(response.context["today_next_meeting"], self.meeting)
                self.assertContains(response, f'<h3 id="today-meeting-title">{label}</h3>', html=True)
                self.assertContains(response, "Geplanter Beginn:")
        self.meeting.state = "finished"
        self.meeting.save(update_fields=["state"])
        response = self.client.get("/")
        self.assertEqual(response.context["today_next_meeting"], future)
        self.assertContains(response, '<h3 id="today-meeting-title">Nächste Sitzung</h3>', html=True)

    def test_running_meeting_still_requires_existing_read_permission(self):
        now = timezone.now()
        hidden = self.other_meeting("Nicht sichtbare Sitzung", now - timedelta(hours=1), "live")
        with patch("core.home_tasks.meeting_access", side_effect=lambda ctx, action, obj: obj != hidden):
            response = self.client.get("/")
        self.assertEqual(response.context["today_next_meeting"], self.meeting)
        self.assertNotContains(response, hidden.title)
