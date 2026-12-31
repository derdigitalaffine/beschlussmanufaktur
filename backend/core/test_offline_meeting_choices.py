from datetime import datetime, UTC
from unittest.mock import patch
from uuid import UUID

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .invitation_letter import invitation_time
from .models import AuditEvent, Meeting, MeetingLease, OfflineReceipt, Organization, RegistryRecord
from .test_meetings import MeetingFixture


@override_settings(SERVER_ROLE="internal")
class OfflineMeetingChoicesTests(MeetingFixture, TestCase):
    def setUp(self):
        super().setUp()
        # Context and membership already exist before the test clock.
        self.now = timezone.now().replace(microsecond=0) + timezone.timedelta(minutes=1)
        self.meeting.starts_at = self.now - timezone.timedelta(days=2)
        self.meeting.ends_at = self.now - timezone.timedelta(days=2, hours=-1)
        self.meeting.state = "finished"
        self.meeting.save(update_fields=["starts_at", "ends_at", "state"])

    def meeting_at(self, number, start, end, *, state="invited", committee=None, organization=None):
        return Meeting.objects.create(
            pk=UUID(int=number), organization=organization or self.org,
            committee=committee or self.committee, title="Gleichnamige Sitzung",
            starts_at=start, ends_at=end, location="Fiktiver Sitzungsort",
            chair=self.chair, scribe=self.clerk, created_by=self.clerk,
            statutory_count=13, state=state,
        )

    def offsets(self, number, start_minutes, end_minutes, **kwargs):
        return self.meeting_at(number, self.now + timezone.timedelta(minutes=start_minutes),
                               self.now + timezone.timedelta(minutes=end_minutes), **kwargs)

    def options(self, clock=None):
        with patch("core.offline_views.timezone.now", return_value=clock or self.now):
            result = self.client.get(reverse("offline_meetings"))
        self.assertEqual(result.status_code, 200)
        payload = result.json()
        self.assertEqual(set(payload), {"meetings"})
        for choice in payload["meetings"]:
            self.assertEqual(set(choice), {"id", "title"})
        self.assertEqual(len({choice["id"] for choice in payload["meetings"]}), len(payload["meetings"]))
        return payload["meetings"]

    def labels(self, choices):
        return [{"id": str(obj.pk), "title": "{} · {} · {}".format(
            invitation_time({"starts_at": obj.starts_at.isoformat(), "ends_at": obj.ends_at.isoformat()}),
            obj.committee.name, obj.title)} for obj in choices]

    def sign_in_as(self, user, context):
        self.client.force_login(user)
        session = self.client.session
        session["context_id"] = str(context.pk)
        session.save()

    def examples(self):
        other = RegistryRecord.objects.create(organization=self.org, kind="committee", name="Anderes Gremium")
        foreign_org = Organization.objects.create(name="Fiktive andere Körperschaft", kind="municipality")
        foreign_committee = RegistryRecord.objects.create(
            organization=foreign_org, kind="committee", name="Fremdes Gremium",
        )
        self.offsets(90, 5, 65, organization=foreign_org, committee=foreign_committee)
        # Exact start included in current planned window; state is not a sort key.
        current_start = self.offsets(11, 0, 20, state="preparation")
        current_recent = self.offsets(12, -15, 45, state="finished")
        current_older = self.offsets(13, -120, 30)
        # Reverse creation order deliberately; equal future start sorted by PK.
        next_b = self.offsets(22, 90, 150)
        next_a = self.offsets(21, 90, 150)
        next_other = self.offsets(23, 90, 150, committee=other)
        next_after = self.offsets(24, 180, 240)
        far = self.offsets(25, 1440, 1560)
        # Exact end belongs to historical planned windows, equal past start by PK.
        historic_b = self.offsets(32, -60, 0)
        historic_a = self.offsets(31, -60, 0)
        historic_old = self.offsets(33, -600, -500)
        return (current_start, current_recent, current_older,
                next_a, next_b, next_other, next_after, far,
                historic_a, historic_b, historic_old, self.meeting)

    def test_planned_current_next_then_history_and_ties_without_mutation(self):
        expected = self.examples()
        before = list(Meeting.objects.order_by("pk").values())
        counts = (MeetingLease.objects.count(), OfflineReceipt.objects.count(), AuditEvent.objects.count())
        with timezone.override("Europe/Berlin"):
            self.assertEqual(self.options(), self.labels(expected))
            self.assertEqual(self.options(), self.labels(expected))
            # When the planned current windows have all ended, the earliest
            # future time becomes the first option, not the farthest.
            after = self.now + timezone.timedelta(minutes=60)
            future_then_history = (
                *expected[3:8], *expected[:2], *expected[8:10], expected[2], *expected[10:],
            )
            self.assertEqual(self.options(after), self.labels(future_then_history))
            same_time_labels = [self.labels([obj])[0]["title"] for obj in (expected[3], expected[5])]
            self.assertNotEqual(*same_time_labels)
        self.assertEqual(list(Meeting.objects.order_by("pk").values()), before)
        self.assertEqual((MeetingLease.objects.count(), OfflineReceipt.objects.count(), AuditEvent.objects.count()), counts)

    def test_member_choices_keep_existing_read_scope_without_preparation_or_other_committee(self):
        expected = self.examples()
        self.sign_in_as(self.member, self.m)
        with timezone.override("Europe/Berlin"):
            # Same ordering among the existing authorized subset; neither the
            # current preparation nor the other committee/organization is added.
            allowed = (expected[1], expected[2], expected[3], expected[4],
                       expected[6], expected[7], *expected[8:])
            self.assertEqual(self.options(), self.labels(allowed))
            self.assertEqual(self.options(), self.labels(allowed))

    def test_shared_local_time_formatter_including_midnight_and_offset_change(self):
        midnight = self.meeting_at(
            41, datetime(2027, 1, 3, 22, 30, tzinfo=UTC),
            datetime(2027, 1, 4, 1, 0, tzinfo=UTC),
        )
        autumn = self.meeting_at(
            42, datetime(2027, 10, 31, 0, 30, tzinfo=UTC),
            datetime(2027, 10, 31, 1, 30, tzinfo=UTC),
        )
        with timezone.override("Europe/Berlin"):
            actual = {choice["id"]: choice["title"] for choice in self.options()}
            self.assertEqual(actual[str(midnight.pk)],
                             "03.01.2027, 23:30 bis 04.01.2027, 02:00 Uhr · Rat · Gleichnamige Sitzung")
            # Deliberately use the same formatter, including #379's offset
            # contract after its separate upstream integration.
            self.assertEqual(actual[str(autumn.pk)], self.labels([autumn])[0]["title"])
