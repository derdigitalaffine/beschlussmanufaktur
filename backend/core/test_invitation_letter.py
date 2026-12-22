import io
from datetime import timedelta
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from pypdf import PdfReader

from .invitation_packets import packet
from .meetings_service import issue, meeting_snapshot
from .models import InvitationDelivery, MeetingInvitation
from .test_meetings import MeetingFixture


class InvitationLetterTests(MeetingFixture, TestCase):
    def pdf_text(self, binary):
        reader = PdfReader(io.BytesIO(binary))
        return "\n".join(page.extract_text() for page in reader.pages), reader

    def test_pdf_uses_issued_chair_and_separates_agendas(self):
        self.chair.first_name, self.chair.last_name = "Mara", "Muster"
        self.chair.save()
        self.item(False)
        self.item(True)
        inv = self.invite()
        self.chair.last_name = "Später"
        self.chair.save()
        path = reverse("meeting_invitation_download", args=[inv.pk, "pdf"])
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        text, reader = self.pdf_text(response.content)
        for label in ("Einladung zur Sitzung", "Guten Tag", "Vorsitz des Gremiums", "Mara Muster",
                      "Ausgestellt am", "Sitzungsort: Rathaus", "Fassung 1", "Öffentlicher Teil",
                      "Nichtöffentlicher Teil"):
            self.assertIn(label, text)
        self.assertLess(text.index("Öffentlicher Teil"), text.index("Nichtöffentlicher Teil"))
        self.assertNotIn("Später", text)
        self.assertNotIn(self.chair.email, text)
        self.assertNotIn("verkürzten Einladungsfrist", text)
        self.assertTrue(any(page.get("/Annots") for page in reader.pages))

    def test_personal_standalone_letter_matches_cover_and_preserves_older_revision(self):
        self.clerk.first_name, self.clerk.last_name = "Nora", "Muster"
        self.clerk.save()
        self.item()
        first = self.invite()
        self.meeting.refresh_from_db()
        second = issue(self.c, self.meeting.pk, self.meeting.version, "Nur intern dokumentiert")
        self.clerk.last_name = "Später"
        self.clerk.save()
        for version in (first, second):
            single = reverse("meeting_invitation_download", args=[version.pk, "anschreiben"])
            combined = reverse("meeting_invitation_download", args=[version.pk, "pdf"])
            response = self.client.get(single)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response["Content-Type"], "application/pdf")
            self.assertIn(f"-r{version.revision}-anschreiben.pdf", response["Content-Disposition"])
            text, reader = self.pdf_text(response.content)
            self.assertEqual(len(reader.pages), 1)
            self.assertIn("Nora Muster", text)
            self.assertNotIn("Später", text)
            self.assertNotIn("Nur intern dokumentiert", text)
            self.assertNotIn("Öffentlicher TOP", text)
            cover = PdfReader(io.BytesIO(self.client.get(combined).content)).pages[0].extract_text()
            self.assertEqual(text.strip(), cover.split("Seite 1 /")[0].strip())
            self.assertEqual("aktualisierte Fassung" in text, version.revision == 2)
        detail = self.client.get(reverse("meeting_detail", args=[self.meeting.pk]))
        self.assertContains(detail, "Anschreiben als PDF herunterladen", count=4)

    def test_standalone_denies_unrelated_or_revoked_recipient(self):
        self.item()
        inv = self.invite()
        path = reverse("meeting_invitation_download", args=[inv.pk, "anschreiben"])
        self.c.revoked_at = timezone.now()
        self.c.save()
        self.assertEqual(self.client.get(path).status_code, 403)

    def test_preview_requires_invite_right_and_does_not_issue(self):
        self.item(True)
        self.item(False)
        path = reverse("meeting_invite", args=[self.meeting.pk])
        response = self.client.get(path)
        self.assertContains(response, "Vorschau des Anschreibens")
        self.assertContains(response, "tatsächlichen Zugang nicht feststellen")
        self.assertContains(response, "Nichtöffentlicher Teil")
        self.assertContains(response, "24 Stunden")
        self.assertFalse(MeetingInvitation.objects.exists())
        self.client.force_login(self.member)
        session = self.client.session
        session["context_id"] = str(self.m.pk)
        session.save()
        self.assertEqual(self.client.get(path).status_code, 403)

    def test_minimum_four_days_requires_reason_and_urgent_notice(self):
        self.item()
        now = timezone.now()
        self.meeting.refresh_from_db()
        self.meeting.invitation_days = 1
        self.meeting.starts_at = now + timedelta(days=2)
        self.meeting.ends_at = self.meeting.starts_at + timedelta(hours=2)
        self.meeting.save()
        with patch("core.meetings_service.timezone.now", return_value=now):
            with self.assertRaisesMessage(ValidationError, "vier volle Kalendertage"):
                issue(self.c, self.meeting.pk, self.meeting.version, "", True)
            invitation = issue(self.c, self.meeting.pk, self.meeting.version, "Nur intern", True)
        personal = InvitationDelivery.objects.get(invitation=invitation, user=self.member).snapshot
        self.assertTrue(personal["letter"]["shortened"])
        text, _ = self.pdf_text(packet(personal))
        self.assertIn("Hinweis zur verkürzten Einladungsfrist", text)
        self.assertIn("§ 34 Abs. 3 GemO Rheinland-Pfalz", text)
        self.assertNotIn("Nur intern", text)

    def test_configured_local_minimum_and_exact_boundary(self):
        self.item()
        now = timezone.now()
        self.meeting.refresh_from_db()
        self.meeting.rules = {"short_notice_min_hours": 24}
        self.meeting.starts_at = now + timedelta(hours=23, minutes=59)
        self.meeting.ends_at = self.meeting.starts_at + timedelta(hours=1)
        self.meeting.save()
        with patch("core.meetings_service.timezone.now", return_value=now):
            with self.assertRaisesMessage(ValidationError, "örtliche Mindestfrist von 24 Stunden"):
                issue(self.c, self.meeting.pk, self.meeting.version, "Geprüft", True)
            self.meeting.starts_at += timedelta(minutes=1)
            self.meeting.save(update_fields=["starts_at"])
            self.assertTrue(issue(self.c, self.meeting.pk, self.meeting.version, "Geprüft", True).snapshot["letter"]["shortened"])

    def test_legacy_snapshot_does_not_make_up_a_letter(self):
        self.item()
        text, _ = self.pdf_text(packet(meeting_snapshot(self.meeting)))
        self.assertIn("Einladung", text)
        self.assertNotIn("Ausgestellt am", text)
        self.assertNotIn("Mit freundlichen Grüßen", text)
