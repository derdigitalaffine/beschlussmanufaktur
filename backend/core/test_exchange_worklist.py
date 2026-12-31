"""Actual admin worklist: select only visible proposal metadata and explain status."""
from uuid import uuid4

from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from .models import AuditEvent, Membership, Organization, RemoteChange, TransferBatch, User


@override_settings(SERVER_ROLE="internal")
class ExchangeWorklistTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Fiktive Gemeinde", kind="municipality")
        self.other = Organization.objects.create(name="Andere fiktive Gemeinde", kind="municipality")
        self.admin = User.objects.create_user(username="synthetic-transfer-admin", email="transfer-admin@example.invalid")
        self.context = Membership.objects.create(
            user=self.admin, organization=self.org, role=Membership.Role.ORGANIZATION_ADMIN,
        )
        self.client.force_login(self.admin)
        session = self.client.session
        session["context_id"] = str(self.context.pk)
        session.save()
        self.now = timezone.now().replace(microsecond=0)
        self.url = reverse("exchange")

    def change(self, label, organization=None, state="pending", offset=0):
        obj = RemoteChange.objects.create(
            organization_id=(organization or self.org).pk,
            resource_id=uuid4(), actor_id=self.admin.pk,
            base_version=1, context_id=self.context.pk,
            content="FIKTIVER PLATZHALTER " + "x" * 99978,
            reason=label, state=state,
        )
        timestamp = self.now + timezone.timedelta(seconds=offset)
        RemoteChange.objects.filter(pk=obj.pk).update(created_at=timestamp)
        obj.created_at = timestamp
        return obj

    def snapshot(self):
        return (RemoteChange.objects.count(), TransferBatch.objects.count(), AuditEvent.objects.count())

    def test_pending_list_uses_one_metadata_only_select_for_empty_single_and_larger_list(self):
        hidden = self.change("Fiktiver fremder Eintrag", organization=self.other)
        accepted = self.change("Fiktiver abgeschlossener Eintrag", state="accepted")
        expected = []
        for count in (0, 1, 24):
            with self.subTest(count=count):
                while len(expected) < count:
                    i = len(expected)
                    expected.append(self.change(f"Fiktiver Prüfvorgang {i:02d}", offset=i % 3))
                before = self.snapshot()
                with CaptureQueriesContext(connection) as captured:
                    response = self.client.get(self.url)
                    self.assertEqual(response.status_code, 200)
                rows = list(response.context["changes"])
                ordered = sorted(expected, key=lambda x: (-x.created_at.timestamp(), str(x.pk)))
                self.assertEqual([x.pk for x in rows], [x.pk for x in ordered])
                self.assertEqual(self.snapshot(), before)
                sql = [
                    q["sql"] for q in captured.captured_queries
                    if q["sql"].lstrip().upper().startswith("SELECT")
                    and RemoteChange._meta.db_table.lower() in q["sql"].lower()
                ]
                self.assertEqual(len(sql), 1, sql)
                projection = sql[0].upper().split(" FROM ", 1)[0].lower()
                for field in ("id", "reason", "created_at"):
                    self.assertIn(f'"{field}"', projection)
                for field in ("content", "actor_id", "resource_id", "context_id", "base_version"):
                    self.assertNotIn(f'"{field}"', projection)
                for row in rows:
                    self.assertIn("content", row.get_deferred_fields())
                    self.assertContains(response, f'href="{reverse("review_remote", args=[row.pk])}"', count=1)
                self.assertNotContains(response, "FIKTIVER PLATZHALTER")
                self.assertNotContains(response, hidden.reason)
                self.assertNotContains(response, accepted.reason)
                self.assertNotContains(response, reverse("review_remote", args=[hidden.pk]))
                self.assertNotContains(response, reverse("review_remote", args=[accepted.pk]))
                if count:
                    self.assertNotContains(response, "Keine ungeprüften Änderungen")
                else:
                    self.assertContains(response, "Keine ungeprüften Änderungen")

    def test_transfer_limit_and_recorded_status_are_explicit_without_transfer_mutation(self):
        transfers = []
        for i in range(1, 23):
            batch = TransferBatch.objects.create(
                channel="public" if i % 2 else "protected",
                revision=i, payload={"synthetic": "not rendered"},
                attempts=3 if i == 21 else 0,
                delivered_at=self.now if i == 22 else None,
                error="Synthetischer Fehler" if i == 21 else ("Alter Fehler" if i == 22 else ""),
            )
            timestamp = self.now + timezone.timedelta(seconds=i // 2)
            TransferBatch.objects.filter(pk=batch.pk).update(created_at=timestamp)
            batch.created_at = timestamp
            transfers.append(batch)
        before = self.snapshot()
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        expected = sorted(transfers, key=lambda b: (-b.created_at.timestamp(), str(b.pk)))[:20]
        self.assertEqual([b.pk for b in response.context["batches"]], [b.pk for b in expected])
        self.assertEqual(len(response.context["batches"]), 20)
        self.assertContains(response, "Bis zu 20 zuletzt angelegte")
        self.assertContains(response, "systemweite Übertragungsaufträge")
        self.assertContains(response, "Geschützter Bereich")
        self.assertContains(response, "Öffentlicher Bereich")
        self.assertContains(response, "Übertragung bestätigt", count=1)
        self.assertContains(response, "Nicht bestätigt · Fehler vermerkt", count=1)
        self.assertContains(response, "Bestätigung ausstehend", count=18)
        self.assertContains(response, "Synthetischer Fehler", count=1)
        self.assertNotContains(response, "Alter Fehler")
        self.assertContains(response, "Erfasste Versuche: 3", count=1)
        self.assertContains(response, "Bestätigte Übertragung:", count=1)
        self.assertNotContains(response, "not rendered")
        for batch in transfers:
            marker = f"<p>Revision {batch.revision}</p>"
            if batch.pk in {b.pk for b in expected}:
                self.assertContains(response, marker, count=1, html=True)
            else:
                self.assertNotContains(response, marker, html=True)
        self.assertEqual(self.snapshot(), before)
