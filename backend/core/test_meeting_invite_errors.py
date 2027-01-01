from django.test import TestCase
from django.urls import reverse
from django.utils.html import escape

from .models import AuditEvent, InvitationDelivery, MeetingInvitation
from .test_meetings import MeetingFixture


class MeetingInviteErrorTests(MeetingFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.item()
        self.meeting.refresh_from_db()
        self.url = reverse("meeting_invite", args=[self.meeting.pk])

    def assert_no_issue(self, version):
        self.meeting.refresh_from_db()
        self.assertEqual(self.meeting.state, "preparation")
        self.assertEqual(self.meeting.version, version)
        self.assertFalse(MeetingInvitation.objects.filter(meeting=self.meeting).exists())
        self.assertFalse(InvitationDelivery.objects.filter(invitation__meeting=self.meeting).exists())
        self.assertFalse(AuditEvent.objects.filter(action="meeting.invited", object_id=str(self.meeting.pk)).exists())

    def test_initial_preview_has_no_error_summary(self):
        version = self.meeting.version
        response = self.client.get(self.url)
        self.assertContains(response, "Vorschau des Anschreibens")
        self.assertContains(response, "Öffentlicher TOP")
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        self.assertNotContains(response, 'id="invitation-errors-title"')
        self.assertEqual(response.context["form"]["expected_version"].value(), version)
        self.assert_no_issue(version)

    def test_missing_or_invalid_version_and_confirmation_are_explained(self):
        version = self.meeting.version
        for bad in (None, "0", "ungültig"):
            with self.subTest(version=bad):
                data = {"reason": "Notiz zur erneuten Prüfung"}
                if bad is not None:
                    data["expected_version"] = bad
                response = self.client.post(self.url, data)
                form = response.context["form"]
                self.assertTrue(form.errors["expected_version"])
                self.assertTrue(form.errors["confirm"])
                self.assertContains(response, 'aria-labelledby="invitation-errors-title"')
                self.assertContains(response, "Einladung wurde nicht ausgegeben")
                self.assertContains(response, "Sitzungsfassung: " + escape(form.errors["expected_version"][0]))
                self.assertContains(response, escape(form.errors["confirm"][0]))
                self.assertContains(response, 'href="#id_confirm"')
                self.assertContains(response, 'id="id_confirm_error"')
                self.assertContains(response, 'href="#invitation-issue"')
                self.assertContains(response, f'href="{self.url}">Einladung erneut zur Prüfung öffnen')
                self.assertNotContains(response, 'href="#id_expected_version"')
                self.assertContains(response, "Notiz zur erneuten Prüfung")
                self.assertEqual(form["expected_version"].value(), bad)
                self.assert_no_issue(version)
        fresh = self.client.get(self.url)
        self.assertEqual(fresh.context["form"]["expected_version"].value(), version)
        self.assertNotContains(fresh, 'id="invitation-errors-title"')

    def test_stale_version_shows_service_reason_and_explicit_reread(self):
        version = self.meeting.version
        self.assertGreater(version, 1)
        response = self.client.post(self.url, {
            "expected_version": version - 1, "confirm": "on",
            "reason": "Notiz zur alten Fassung",
        })
        form = response.context["form"]
        message = "Sitzungsstand wurde geändert. Bitte neu laden; der vorherige Versandstand bleibt erhalten."
        self.assertEqual(list(form.non_field_errors()), [message])
        self.assertContains(response, message, count=1)
        self.assertContains(response, "Einladung wurde nicht ausgegeben")
        self.assertContains(response, f'href="{self.url}">Einladung erneut zur Prüfung öffnen')
        self.assertContains(response, "Notiz zur alten Fassung")
        self.assertEqual(form["expected_version"].value(), str(version - 1))
        self.assert_no_issue(version)
