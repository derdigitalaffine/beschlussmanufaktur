from datetime import UTC, date, datetime, timedelta
from io import BytesIO

from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone
from pypdf import PdfReader

from .invitation_letter import invitation_time
from .test_meetings import MeetingFixture


class InvitationTimeOffsetsTests(SimpleTestCase):
    def test_normal_cross_day_and_legacy_strings_remain_unchanged(self):
        for start, end, expected in (
            ("2027-01-12T10:00:00Z", "2027-01-12T11:00:00Z", "12.01.2027, 11:00 bis 12:00 Uhr"),
            ("2027-07-14T08:00:00Z", "2027-07-14T09:00:00Z", "14.07.2027, 10:00 bis 11:00 Uhr"),
            ("2027-01-12T22:30:00Z", "2027-01-12T23:30:00Z", "12.01.2027, 23:30 bis 13.01.2027, 00:30 Uhr"),
            ("2027-01-12T10:00:00Z", "", "12.01.2027, 11:00 Uhr"),
            ("2027-01-12T10:00:00", "", "2027-01-12T10:00:00"),
            ("unbekannter Alttermin", "", "unbekannter Alttermin"),
        ):
            with self.subTest(start=start, end=end), timezone.override("Europe/Berlin"):
                self.assertEqual(invitation_time({"starts_at": start, "ends_at": end}), expected)

    def test_changed_offsets_and_repeated_wall_time_are_unambiguous(self):
        for start, end, expected in (
            ("2027-10-31T00:30:00Z", "2027-10-31T01:30:00Z",
             "31.10.2027, 02:30 Uhr (UTC+02:00) bis 02:30 Uhr (UTC+01:00)"),
            ("2027-10-31T00:10:00Z", "2027-10-31T00:20:00Z",
             "31.10.2027, 02:10 Uhr (UTC+02:00) bis 02:20 Uhr (UTC+02:00)"),
            ("2027-10-31T01:10:00Z", "2027-10-31T01:20:00Z",
             "31.10.2027, 02:10 Uhr (UTC+01:00) bis 02:20 Uhr (UTC+01:00)"),
            ("2027-03-28T00:30:00Z", "2027-03-28T01:30:00Z",
             "28.03.2027, 01:30 Uhr (UTC+01:00) bis 03:30 Uhr (UTC+02:00)"),
            ("2027-03-27T22:30:00Z", "2027-03-28T02:30:00Z",
             "27.03.2027, 23:30 Uhr (UTC+01:00) bis 28.03.2027, 04:30 Uhr (UTC+02:00)"),
            ("2027-10-31T01:30:00Z", "", "31.10.2027, 02:30 Uhr (UTC+01:00)"),
        ):
            with self.subTest(start=start, end=end), timezone.override("Europe/Berlin"):
                self.assertEqual(invitation_time({"starts_at": start, "ends_at": end}), expected)


class InvitationTimeOffsetHTTPTests(MeetingFixture, TestCase):
    def test_preview_pdf_cover_and_ics_describe_same_archived_instants(self):
        # Use the next year's autumn clock change so this fixture remains
        # a future meeting when the test suite runs in later years.
        year = timezone.now().year + 1
        last = date(year, 10, 31)
        sunday = last - timedelta(days=(last.weekday() + 1) % 7)
        start = datetime(year, 10, sunday.day, 0, 30, tzinfo=UTC)
        end = start + timedelta(hours=1)
        self.meeting.starts_at, self.meeting.ends_at = start, end
        self.meeting.save(update_fields=["starts_at", "ends_at"])
        self.item()
        label = f"{sunday:%d.%m.%Y}, 02:30 Uhr (UTC+02:00) bis 02:30 Uhr (UTC+01:00)"
        with timezone.override("Europe/Berlin"):
            preview = self.client.get(reverse("meeting_invite", args=[self.meeting.pk]))
            self.assertContains(preview, label)
            invitation = self.invite()
            frozen = invitation.snapshot
            self.assertEqual(datetime.fromisoformat(frozen["starts_at"]), start)
            self.assertEqual(datetime.fromisoformat(frozen["ends_at"]), end)
            for fmt in ("anschreiben", "pdf"):
                response = self.client.get(reverse("meeting_invitation_download", args=[invitation.pk, fmt]))
                self.assertEqual(response.status_code, 200)
                reader = PdfReader(BytesIO(response.content))
                text = " ".join(reader.pages[0].extract_text().split())
                self.assertIn(label, text)
            calendar = self.client.get(reverse("meeting_invitation_download", args=[invitation.pk, "ics"]))
            self.assertEqual(calendar.status_code, 200)
            lines = calendar.content.decode("utf-8").splitlines()
            self.assertIn("DTSTART:" + start.strftime("%Y%m%dT%H%M%SZ"), lines)
            self.assertIn("DTEND:" + end.strftime("%Y%m%dT%H%M%SZ"), lines)
        invitation.refresh_from_db()
        self.assertEqual(invitation.snapshot, frozen)
