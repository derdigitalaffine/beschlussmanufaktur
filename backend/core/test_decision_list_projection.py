"""Actual SQL and visibility checks for the compact decision worklist."""
from datetime import timedelta

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from .models import AgendaItem, Decision, Meeting, Membership, RegistryRecord, User, Vote
from .test_meetings import MeetingFixture


class DecisionListProjectionTests(MeetingFixture, TestCase):
    def setUp(self):
        super().setUp()
        # Isolated fixture only; no real invitation, vote or publication.
        self.meeting.state = "invited"
        self.meeting.rules = {"synthetic": "Nicht benötigte Sitzungsregel" * 1000}
        self.meeting.public_notice = "Nicht benötigte Bekanntmachung" * 200
        self.meeting.save(update_fields=["state", "rules", "public_notice"])
        self.staff = User.objects.create_user(username="synthetic-decision-staff", email="staff-projection@example.invalid",
            first_name="Fiktive", last_name="Zuständigkeit")
        self.staff_context = Membership.objects.create(organization=self.org, user=self.staff, role="author")

    def create_row(self, index, meeting=None, assigned=True):
        meeting = meeting or self.meeting
        large = "Nicht geladener fiktiver Inhalt " * 3000
        item = AgendaItem.objects.create(meeting=meeting, title=f"Fiktiver TOP {index:02d}", position=index+1,
            markdown=large, frozen_template={"synthetic": large}, proposed_by=self.clerk)
        vote = Vote.objects.create(meeting=meeting, item=item, wording=large, mode="manual",
            state="confirmed", opened_version=meeting.version, options=[large], electorate=[large],
            result={"synthetic": large})
        return Decision.objects.create(vote=vote, wording=f"Fiktiver Beschluss {index:02d} " + "Wortlaut " * 500 + "Straßenende",
            result={"synthetic": large}, progress=large, chair_confirmation="Fiktiver Prüfvermerk",
            confirmed_by=self.clerk, responsible=self.staff if assigned else None,
            due_on=timezone.localdate() + timedelta(days=index-2), version=3)

    def fetch(self, params=None):
        with CaptureQueriesContext(connection) as capture:
            response = self.client.get(reverse("decisions"), params or {})
        self.assertEqual(response.status_code, 200)
        queries = [q["sql"] for q in capture.captured_queries if q["sql"].lstrip().upper().startswith("SELECT")]
        candidates = [s for s in queries if re.search(r'\bFROM\s+"core_decision"\b', s)]
        # The closing quote is not a word character; match the table explicitly.
        candidates = [s for s in queries if 'FROM "core_decision"' in s]
        self.assertEqual(len(candidates), 1)
        projection = candidates[0].split(' FROM ', 1)[0]
        for table, field in (
            ("core_decision", "wording"), ("core_decision", "status"),
            ("core_decision", "due_on"), ("core_decision", "responsible_id"),
            ("core_decision", "version"), ("core_vote", "meeting_id"), ("core_vote", "item_id"),
            ("core_agendaitem", "title"), ("core_meeting", "title"), ("core_meeting", "starts_at"),
            ("core_meeting", "organization_id"), ("core_meeting", "committee_id"), ("core_meeting", "state"),
            ("core_meeting", "chair_id"), ("core_meeting", "scribe_id"), ("core_meeting", "permission_snapshot"),
            ("core_registryrecord", "id"), ("core_user", "first_name"), ("core_user", "last_name"), ("core_user", "email"),
        ):
            self.assertIn(f'"{table}"."{field}"', projection)
        for table, fields in (
            ("core_decision", ("progress", "result", "chair_confirmation", "confirmed_by_id")),
            ("core_vote", ("wording", "result", "electorate", "options")),
            ("core_agendaitem", ("markdown", "frozen_template", "public_title")),
            ("core_meeting", ("rules", "public_notice", "authority_base")),
            ("core_registryrecord", ("name", "details")),
            ("core_user", ("password", "last_login", "is_superuser")),
        ):
            for field in fields:
                self.assertNotIn(f'"{table}"."{field}"', projection)
        for table in ("core_vote", "core_agendaitem", "core_meeting", "core_registryrecord"):
            self.assertFalse(any(f'FROM "{table}"' in sql for sql in queries), f"Unexpected deferred read: {table}")
        standalone_user_queries = sum('FROM "core_user"' in s for s in queries)
        self.assertNotContains(response, "Nicht geladener fiktiver Inhalt")
        return response, standalone_user_queries

    def ids(self, response):
        return [obj.pk for obj in response.context["page"].object_list]

    def login(self, user, context):
        self.client.force_login(user)
        session = self.client.session
        session["context_id"] = str(context.pk)
        session.save()

    def test_list_loads_single_compact_candidate_query_for_zero_one_and_twenty_four_rows(self):
        empty, users_empty = self.fetch()
        self.assertEqual(self.ids(empty), [])
        first = self.create_row(0)
        one, users_one = self.fetch()
        self.assertEqual(self.ids(one), [first.pk])
        self.assertContains(one, "Fiktive Zuständigkeit")
        self.assertContains(one, f'href="{reverse("decision", args=[first.pk])}"')
        expected = [first.pk] + [self.create_row(i).pk for i in range(1, 24)]
        many, users_many = self.fetch({"q": "STRASSENENDE"})
        self.assertEqual(self.ids(many), expected)
        self.assertEqual(many.context["accessible_count"], 24)
        self.assertEqual(many.context["page"].paginator.count, 24)
        self.assertEqual(many.context["overdue_count"], 2)
        self.assertEqual(users_empty, users_one)
        self.assertEqual(users_one, users_many)
        self.assertContains(many, "Fiktive Zuständigkeit", count=24)

    def test_existing_role_scope_counts_and_filters_remain_unchanged(self):
        first = self.create_row(0)
        second = self.create_row(1, assigned=False)
        committee = RegistryRecord.objects.create(organization=self.org, kind="committee", name="Anderes fiktives Gremium")
        other = Meeting.objects.create(organization=self.org, committee=committee, title="Andere fiktive Sitzung",
            starts_at=self.meeting.starts_at, ends_at=self.meeting.ends_at, location="Fiktiver Raum",
            chair=self.chair, scribe=self.clerk, created_by=self.clerk, state="invited")
        hidden = self.create_row(2, meeting=other, assigned=False)
        self.login(self.member, self.m)
        member, _ = self.fetch({"q": "STRASSENENDE"})
        self.assertEqual(self.ids(member), [first.pk, second.pk])
        self.assertEqual(member.context["accessible_count"], 2)
        self.assertNotContains(member, reverse("decision", args=[hidden.pk]))
        self.login(self.staff, self.staff_context)
        assigned, _ = self.fetch({"focus": "mine", "q": "STRASSENENDE"})
        self.assertEqual(self.ids(assigned), [first.pk])
        self.assertEqual(assigned.context["accessible_count"], 1)
        self.assertEqual(assigned.context["mine_count"], 1)
        self.assertNotContains(assigned, reverse("decision", args=[second.pk]))
        self.assertNotContains(assigned, reverse("decision", args=[hidden.pk]))
        self.login(self.clerk, self.c)
        all_rows, _ = self.fetch({"state": "open"})
        self.assertEqual(self.ids(all_rows), [first.pk, second.pk, hidden.pk])
        self.assertEqual(all_rows.context["accessible_count"], 3)
