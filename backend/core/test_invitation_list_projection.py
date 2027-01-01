"""The actual meeting detail does not load the complete global archive list."""
from hashlib import sha256
import json

from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from .models import InvitationDelivery, MeetingInvitation, Membership
from .test_meetings import MeetingFixture


@override_settings(SERVER_ROLE="internal")
class InvitationListProjectionTests(MeetingFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.meeting.state = "invited"
        self.meeting.save(update_fields=["state"])
        self.url = reverse("meeting_detail", args=[self.meeting.pk])
        self.assertEqual(self.client.get(self.url).status_code, 200)  # Existing recent item is warm.

    def make_delivery(self, revision, context=None, user=None, letter=False, seen=False):
        global_archive = {
            "title": "Fiktiver Gesamtarchivstand",
            "unused_global_fixture": "FIKTIVER GLOBALARCHIVINHALT " + "x" * 200000,
        }
        invitation = MeetingInvitation.objects.create(
            meeting=self.meeting, revision=revision, snapshot=global_archive,
            digest=sha256(json.dumps(global_archive, sort_keys=True).encode()).hexdigest(),
            reason="Fiktiver Versandgrund", issued_by=self.clerk,
        )
        personal = {
            "context_id": str((context or self.c).pk), "id": str(self.meeting.pk),
            "title": "Fiktiver persönlicher Versandstand",
            "starts_at": self.meeting.starts_at.isoformat(),
            "ends_at": self.meeting.ends_at.isoformat(), "location": "Fiktiver Saal",
        }
        if letter:
            personal["letter"] = {"fictitious": True}
        delivery = InvitationDelivery.objects.create(
            invitation=invitation, user=user or self.clerk, snapshot=personal,
            delivered_at=timezone.now() if seen else None,
            seen_at=timezone.now() if seen else None,
        )
        return delivery

    def get_detail(self, expected, excluded=()):
        with CaptureQueriesContext(connection) as captured:
            response = self.client.get(self.url)
            self.assertEqual(response.status_code, 200)
        queries = [
            q["sql"] for q in captured.captured_queries
            if q["sql"].lstrip().upper().startswith("SELECT")
        ]
        rows = list(response.context["deliveries"])
        self.assertEqual([row.pk for row in rows], [row.pk for row in reversed(expected)])
        list_queries = [sql for sql in queries if InvitationDelivery._meta.db_table.lower() in sql.lower()]
        self.assertEqual(len(list_queries), 1, list_queries)
        projection = list_queries[0].upper().split(" FROM ", 1)[0].lower()
        invite_table = MeetingInvitation._meta.db_table.lower()
        delivery_table = InvitationDelivery._meta.db_table.lower()
        for field in ("revision", "created_at"):
            self.assertIn(f'"{invite_table}"."{field}"', projection)
        for field in ("snapshot", "digest", "reason", "issued_by_id"):
            self.assertNotIn(f'"{invite_table}"."{field}"', projection)
        for field in ("snapshot", "delivered_at", "seen_at", "error"):
            self.assertIn(f'"{delivery_table}"."{field}"', projection)
        self.assertNotIn(f'"{delivery_table}"."user_id"', projection)
        for row, original in zip(rows, reversed(expected)):
            self.assertIn("snapshot", row.invitation.get_deferred_fields())
            self.assertIn("digest", row.invitation.get_deferred_fields())
            self.assertEqual(row.snapshot, original.snapshot)
            revision = original.invitation.revision
            self.assertContains(response, f"<h3>Versandstand {revision}</h3>", count=1, html=True)
            for fmt in ("pdf", "ics"):
                link = reverse("meeting_invitation_download", args=[original.invitation_id, fmt])
                self.assertContains(response, f'href="{link}"', count=1)
            letter = reverse("meeting_invitation_download", args=[original.invitation_id, "anschreiben"])
            if original.snapshot.get("letter"):
                self.assertContains(response, f'href="{letter}"', count=1)
            else:
                self.assertNotContains(response, letter)
            seen = reverse("meeting_invitation_seen", args=[original.pk])
            if original.seen_at:
                self.assertNotContains(response, seen)
            else:
                self.assertContains(response, f'action="{seen}"', count=1)
        for row in excluded:
            link = reverse("meeting_invitation_download", args=[row.invitation_id, "ics"])
            self.assertNotContains(response, link)
        self.assertNotContains(response, "FIKTIVER GLOBALARCHIVINHALT")
        if expected:
            self.assertNotContains(response, "Kein persönlicher Versandstand")
        else:
            self.assertContains(response, "Kein persönlicher Versandstand")
        return len(queries)

    def test_list_reads_one_projection_and_constant_queries_across_archive_count(self):
        other_context = Membership.objects.create(
            organization=self.org, user=self.clerk, role="organization_admin",
        )
        excluded = (
            self.make_delivery(80, context=other_context),
            self.make_delivery(81, context=self.m, user=self.member),
        )
        expected = []
        baseline = None
        for count in (0, 1, 24):
            with self.subTest(count=count):
                while len(expected) < count:
                    revision = len(expected) + 1
                    expected.append(self.make_delivery(revision, letter=revision % 2 == 0,
                                                       seen=revision % 3 == 0))
                queries = self.get_detail(expected, excluded)
                if baseline is None:
                    baseline = queries
                self.assertEqual(queries, baseline)
        for original in expected:
            stored = InvitationDelivery.objects.select_related("invitation").get(pk=original.pk)
            self.assertEqual(stored.snapshot, original.snapshot)
            self.assertEqual(stored.seen_at, original.seen_at)
            self.assertEqual(stored.invitation.digest, original.invitation.digest)
            self.assertEqual(stored.invitation.snapshot, original.invitation.snapshot)

    def test_personal_ics_still_uses_original_full_snapshot(self):
        delivery = self.make_delivery(1, letter=True)
        self.get_detail([delivery])
        response = self.client.get(reverse("meeting_invitation_download", args=[delivery.invitation_id, "ics"]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Content-Type"], "text/calendar; charset=utf-8")
        self.assertContains(response, "SUMMARY:Fiktiver persönlicher Versandstand")
        self.assertNotContains(response, "Fiktiver Gesamtarchivstand")
        stored = InvitationDelivery.objects.select_related("invitation").get(pk=delivery.pk)
        self.assertEqual(stored.snapshot, delivery.snapshot)
        self.assertEqual(stored.invitation.snapshot, delivery.invitation.snapshot)
