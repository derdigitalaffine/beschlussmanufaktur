"""Regression for a bounded, fully counted personal dashboard preview."""
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID, uuid4
from weakref import WeakSet

from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from .home_tasks import today_tasks
from .models import AgendaItem, Decision, Meeting, Organization, RegistryRecord, Vote
from .test_meetings import MeetingFixture


class Candidate:
    def __init__(self, number, due):
        self.pk = UUID(int=number)
        self.due_on = due


@override_settings(SERVER_ROLE="internal")
class BoundedTodayDecisionTests(SimpleTestCase):
    def test_lazy_iterator_checks_every_candidate_but_retains_only_small_preview(self):
        today = date(2026, 12, 31)
        user = SimpleNamespace(pk=uuid4(), is_authenticated=True)
        context = SimpleNamespace(organization=SimpleNamespace(name="Testgemeinde"), user_id=user.pk)
        offsets = (None, -5, 0, -2, 4, -5, 0)

        for size in (0, 1, 4, 5, 500):
            for reverse in (False, True):
                with self.subTest(size=size, reverse=reverse):
                    specs = [
                        (n, None if offsets[n % len(offsets)] is None
                         else today + timedelta(days=offsets[n % len(offsets)]))
                        for n in range(1, size + 1)
                    ]
                    if reverse:
                        specs.reverse()
                    visible = [(n, due) for n, due in specs if n % 7 != 0]
                    expected = sorted(visible, key=lambda spec: (
                        not bool(spec[1] and spec[1] < today),
                        spec[1] is None, spec[1] or date.max, str(UUID(int=spec[0])),
                    ))[:4]
                    checked = []
                    live = WeakSet()
                    peak = 0

                    def stream():
                        nonlocal peak
                        for number, due in specs:
                            row = Candidate(number, due)
                            live.add(row)
                            peak = max(peak, len(live))
                            yield row

                    # A real callable (not MagicMock) avoids retaining every
                    # candidate through mock.call_args_list in this test.
                    def read_permission(actual_context, row):
                        self.assertIs(actual_context, context)
                        checked.append(row.pk.int)
                        return row.pk.int % 7 != 0

                    with (
                        patch("core.home_tasks.Meeting.objects.filter") as meetings,
                        patch("core.home_tasks.Decision.objects.filter") as decisions,
                        patch("core.home_tasks.timezone.localdate", return_value=today),
                        patch("core.decision_views.access", new=read_permission),
                    ):
                        meetings.return_value.select_related.return_value.annotate.return_value.filter.return_value.order_by.return_value.iterator.return_value = []
                        candidates = decisions.return_value.exclude.return_value.select_related.return_value
                        candidates.iterator.return_value = stream()
                        actual = today_tasks(context, user)
                        decisions.assert_called_once_with(
                            vote__meeting__organization=context.organization, responsible=user,
                        )
                        decisions.return_value.exclude.assert_called_once_with(
                            status__in=("closed", "not_required"),
                        )
                        candidates.iterator.assert_called_once_with(chunk_size=100)

                    self.assertEqual(checked, [n for n, _ in specs])
                    self.assertEqual(actual["today_open_count"], len(visible))
                    self.assertEqual(
                        [(row.pk, row.due_on, row.overdue) for row in actual["today_decisions"]],
                        [(UUID(int=n), due, bool(due and due < today)) for n, due in expected],
                    )
                    # On the repo's CPython runtime, weak references count live
                    # synthetic task objects, not total process/DB memory. Some
                    # temporary references are normal, but retaining all 500
                    # candidates when displaying four must fail this test.
                    self.assertLessEqual(peak, 10)


@override_settings(SERVER_ROLE="internal")
class DashboardTodayBoundedDecisionTests(MeetingFixture, TestCase):
    def add_task(self, meeting, number, title, offset, status="open", responsible=None):
        item = AgendaItem.objects.create(
            meeting=meeting, position=number, title=title, proposed_by=self.clerk,
        )
        vote = Vote.objects.create(
            meeting=meeting, item=item, wording="Fiktiver Beschluss", mode="manual",
            state="confirmed", opened_version=meeting.version, result={"outcome": "accepted"},
        )
        return Decision.objects.create(
            id=UUID(int=number), vote=vote, wording="Fiktiver Beschluss",
            chair_confirmation="Synthetische Feststellung", confirmed_by=self.clerk,
            responsible=responsible if responsible is not None else self.clerk,
            due_on=None if offset is None else timezone.localdate() + timedelta(days=offset),
            status=status,
        )

    def test_dashboard_returns_four_prioritized_tasks_and_full_personal_open_count(self):
        # Put ties and larger IDs first on purpose; ordering must not depend on
        # model/DB iteration order, and all open, personal tasks are counted.
        tasks = [
            self.add_task(self.meeting, 9, "Weitere eigene Aufgabe A", -5),
            self.add_task(self.meeting, 2, "Eigene Aufgabe B", -5, "in_progress"),
            self.add_task(self.meeting, 5, "Eigene Aufgabe C", -5, "reported"),
            self.add_task(self.meeting, 1, "Eigene Aufgabe D", -5),
            self.add_task(self.meeting, 90, "Überfällige eigene Aufgabe E", -9),
            self.add_task(self.meeting, 11, "Eigene Aufgabe heute", 0),
            self.add_task(self.meeting, 12, "Eigene Aufgabe Zukunft", 4),
            self.add_task(self.meeting, 13, "Eigene Aufgabe ohne Frist", None),
        ]
        excluded = [
            self.add_task(self.meeting, 14, "Abgeschlossene Testaufgabe", -30, "closed"),
            self.add_task(self.meeting, 15, "Nicht erforderliche Testaufgabe", -31, "not_required"),
            self.add_task(self.meeting, 16, "Andere zuständige Person", -32, responsible=self.chair),
        ]
        other_org = Organization.objects.create(name="Andere Testgemeinde", kind="association")
        other_committee = RegistryRecord.objects.create(organization=other_org, kind="committee", name="Anderer Rat")
        other_meeting = Meeting.objects.create(
            organization=other_org, committee=other_committee, title="Andere Sitzung",
            starts_at=self.meeting.starts_at, ends_at=self.meeting.ends_at,
            chair=self.chair, scribe=self.clerk, created_by=self.clerk, statutory_count=13,
        )
        excluded.append(self.add_task(other_meeting, 17, "Andere Körperschaft", -33))

        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        expected = [tasks[4], tasks[3], tasks[1], tasks[2]]
        actual = response.context["today_decisions"]
        self.assertEqual([row.pk for row in actual], [row.pk for row in expected])
        self.assertEqual(response.context["today_open_count"], len(tasks))
        self.assertTrue(all(row.overdue for row in actual))
        for row in expected:
            self.assertContains(response, row.vote.item.title)
        for row in tasks + excluded:
            if row not in expected:
                self.assertNotContains(response, row.vote.item.title)
