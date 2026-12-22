from django.test import TestCase, override_settings
from django.urls import reverse

from .meetings_service import issue
from .models import InvitationDelivery, Membership
from .test_meetings import MeetingFixture


@override_settings(SERVER_ROLE="internal")
class MeetingInvitationReceiptTests(MeetingFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.item()
        invitation = self.invite()
        self.delivery = InvitationDelivery.objects.get(invitation=invitation, user=self.member)
        self.detail_url = reverse("meeting_detail", args=[self.meeting.pk])
        self.seen_url = reverse("meeting_invitation_seen", args=[self.delivery.pk])
        self.client.force_login(self.member)
        self.select_context(self.m)

    def select_context(self, membership):
        session = self.client.session
        session["context_id"] = str(membership.pk)
        session.save()

    def test_receipt_is_visible_and_first_acknowledgement_is_preserved(self):
        self.assertContains(self.client.get(self.detail_url), "Kenntnisnahme vermerken")
        self.assertRedirects(self.client.post(self.seen_url), self.detail_url)
        self.delivery.refresh_from_db()
        first = self.delivery.seen_at
        self.assertIsNotNone(first)
        confirmed = self.client.get(self.detail_url)
        self.assertContains(confirmed, "Kenntnisnahme vermerkt am")
        self.assertNotContains(confirmed, "Kenntnisnahme vermerken")
        self.assertContains(confirmed, "ersetzen keinen rechtlichen Zugangsnachweis")
        self.assertRedirects(self.client.post(self.seen_url), self.detail_url)
        self.delivery.refresh_from_db()
        self.assertEqual(self.delivery.seen_at, first)

    def test_other_role_can_read_meeting_but_not_see_or_mark_this_delivery(self):
        other = Membership.objects.create(organization=self.org, user=self.member, role="clerk")
        self.delivery.error = "Synthetischer Versandhinweis des Empfängers"
        self.delivery.save(update_fields=["error"])
        self.assertContains(self.client.get(self.detail_url), self.delivery.error)

        self.select_context(other)
        page = self.client.get(self.detail_url)
        self.assertContains(page, self.meeting.title)
        self.assertContains(page, "Kein persönlicher Versandstand")
        self.assertNotContains(page, self.delivery.error)
        self.assertNotContains(page, self.seen_url)
        self.assertEqual(self.client.post(self.seen_url).status_code, 404)
        self.delivery.refresh_from_db()
        self.assertIsNone(self.delivery.seen_at)

    def test_multiple_deliveries_identify_latest_and_name_actions_by_revision(self):
        self.meeting.refresh_from_db()
        second_invite = issue(self.c, self.meeting.pk, self.meeting.version, "Synthetischer Nachtrag")
        second_delivery = InvitationDelivery.objects.get(invitation=second_invite, user=self.member)
        self.assertEqual(second_invite.revision, 2)
        page = self.client.get(self.detail_url)
        self.assertContains(page, "<h3>Versandstand 2</h3>", html=True)
        self.assertContains(page, "<h3>Versandstand 1</h3>", html=True)
        self.assertLess(page.content.index(b"<h3>Versandstand 2"), page.content.index(b"<h3>Versandstand 1"))
        self.assertContains(page, "Neuester in diesem Arbeitskontext", count=1)
        self.assertContains(page, '<time class="meeting-invitation-created" datetime=', count=2)
        for delivery in (self.delivery, second_delivery):
            revision = delivery.invitation.revision
            for kind, text in (("pdf", "PDF-Gesamtmappe herunterladen"), ("ics", "Kalenderdatei herunterladen")):
                url = reverse("meeting_invitation_download", args=[delivery.invitation_id, kind])
                self.assertContains(page, f'<a href="{url}" aria-label="{text}: Versandstand {revision}">{text}</a>', html=True)
            self.assertContains(page, f'aria-label="Kenntnisnahme vermerken: Versandstand {revision}"')

        self.assertRedirects(self.client.post(self.seen_url), self.detail_url)
        self.delivery.refresh_from_db()
        second_delivery.refresh_from_db()
        self.assertIsNotNone(self.delivery.seen_at)
        self.assertIsNone(second_delivery.seen_at)
        page = self.client.get(self.detail_url)
        self.assertNotContains(page, 'aria-label="Kenntnisnahme vermerken: Versandstand 1"')
        self.assertContains(page, 'aria-label="Kenntnisnahme vermerken: Versandstand 2"')

        other = Membership.objects.create(organization=self.org, user=self.member, role="clerk")
        self.select_context(other)
        page = self.client.get(self.detail_url)
        self.assertNotContains(page, "Neuester in diesem Arbeitskontext")
        self.assertNotContains(page, "PDF-Gesamtmappe herunterladen")
