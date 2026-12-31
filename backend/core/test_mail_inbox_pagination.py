"""Authenticated inbox review keeps the canonical page and read scope."""
from datetime import timedelta
from urllib.parse import urlencode

from django.conf import settings
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import AuditEvent, MailReceipt, Membership, Organization, User


@override_settings(SERVER_ROLE="internal")
class MailInboxPaginationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name="Fiktive Testgemeinde", kind="association")
        cls.actor = User.objects.create_user(username="mail-review-fixture", email="mail-review@example.invalid")
        cls.membership = Membership.objects.create(
            user=cls.actor, organization=cls.org, role=Membership.Role.ORGANIZATION_ADMIN,
        )
        other_org = Organization.objects.create(name="Andere Testgemeinde", kind="association")
        own = MailReceipt.objects.bulk_create([
            MailReceipt(organization=cls.org, mailbox="fixture-own", uidvalidity=1, uid=n,
                        category="fixture", subject=f"Fiktive Nachricht {n}", preview="Fiktiver Inhalt")
            for n in range(1, 46)
        ])
        other = MailReceipt.objects.create(
            organization=other_org, mailbox="fixture-other", uidvalidity=1, uid=1,
            category="fixture", subject="Fremde Testnachricht", preview="Fiktiver nicht angezeigter Inhalt",
        )
        cls.other_id = other.pk
        own_ids = [row.pk for row in own]
        received = timezone.now() - timedelta(days=1)
        # Exact ties spanning a page boundary. An independent newer group
        # makes sure descending receipt time remains the primary order.
        MailReceipt.objects.filter(pk__in=own_ids).update(received_at=received)
        newest_ids = own_ids[:5]
        MailReceipt.objects.filter(pk__in=newest_ids).update(received_at=received + timedelta(hours=1))
        cls.expected_ids = sorted(newest_ids, reverse=True) + sorted(own_ids[5:], reverse=True)

    def setUp(self):
        self.client = Client(enforce_csrf_checks=True)
        self.client.force_login(self.actor)
        session = self.client.session
        session["context_id"] = str(self.membership.pk)
        session.save()
        self.url = reverse("mail_inbox")

    def get_page(self, url, expected_number):
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        page = response.context["receipts"]
        self.assertEqual(page.number, expected_number)
        self.assertEqual(page.paginator.count, 45)
        self.assertEqual(page.paginator.num_pages, 3)
        visible = list(page)
        self.assertEqual(
            [row.pk for row in visible],
            self.expected_ids[(expected_number - 1) * 20:expected_number * 20],
        )
        self.assertNotContains(response, "Fremde Testnachricht")
        return response, visible

    def test_review_roundtrip_preserves_page_and_exact_timestamp_ties(self):
        # The existing GET paginator clamps too-large/negative/zero pages to
        # the last page, and non-integers to the first. Keep those same results.
        scenarios = ((None, 1), ("2", 2), ("3", 3), ("999", 3), ("0", 3),
                     ("-1", 3), ("ungültig", 1))
        for requested, canonical in scenarios:
            with self.subTest(requested=requested, canonical=canonical):
                current_url = self.url if requested is None else self.url + "?" + urlencode({"page": requested})
                initial, before = self.get_page(current_url, canonical)
                target = next(row for row in before if row.reviewed_at is None)
                self.assertContains(initial, f'name="receipt" value="{target.pk}"')
                self.assertContains(initial, 'name="csrfmiddlewaretoken"')
                audit_count = AuditEvent.objects.filter(action="mail.reviewed").count()

                saved = self.client.post(
                    current_url, {"receipt": str(target.pk)},
                    HTTP_X_CSRFTOKEN=self.client.cookies[settings.CSRF_COOKIE_NAME].value,
                )
                expected_url = self.url if canonical == 1 else self.url + f"?page={canonical}"
                self.assertRedirects(saved, expected_url, fetch_redirect_response=False)
                target.refresh_from_db()
                self.assertIsNotNone(target.reviewed_at)
                self.assertEqual(target.reviewed_by_id, self.actor.pk)
                self.assertEqual(AuditEvent.objects.filter(action="mail.reviewed").count(), audit_count + 1)
                self.assertTrue(AuditEvent.objects.filter(
                    action="mail.reviewed", actor=self.actor, object_id=str(target.pk),
                ).exists())

                returned, after = self.get_page(expected_url, canonical)
                self.assertEqual([row.pk for row in before], [row.pk for row in after])
                self.assertContains(returned, target.subject)
                self.assertNotContains(returned, f'name="receipt" value="{target.pk}"')
                self.assertIsNotNone(next(row for row in after if row.pk == target.pk).reviewed_at)
        self.assertEqual(MailReceipt.objects.filter(organization=self.org, reviewed_at__isnull=False).count(),
                         len(scenarios))
        self.assertIsNone(MailReceipt.objects.get(pk=self.other_id).reviewed_at)

    def test_empty_inbox_keeps_first_page(self):
        MailReceipt.objects.filter(organization=self.org).delete()
        response = self.client.get(self.url + "?page=99")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["receipts"].number, 1)
        self.assertEqual(response.context["receipts"].paginator.count, 0)
        self.assertContains(response, "Keine Eingänge")
        self.assertNotContains(response, "Fremde Testnachricht")
