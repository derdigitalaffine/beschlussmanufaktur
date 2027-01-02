import hashlib
import json
from copy import deepcopy
from datetime import UTC

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from .invitation_packets import calendar
from .meetings_service import approve_amendment, issue
from .models import InvitationDelivery, MeetingAmendment, MeetingInvitation, Membership, User
from .test_meetings import MeetingFixture


def utc(value):
    return parse_datetime(value).astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


class InvitationCalendarSequenceTests(MeetingFixture, TestCase):
    def properties(self, content):
        self.assertTrue(content.endswith(b"\r\n"))
        physical = content.split(b"\r\n")
        self.assertTrue(all(len(line) <= 75 and b"\r" not in line and b"\n" not in line
                            for line in physical))
        logical = []
        for line in physical:
            if line.startswith(b" "):
                self.assertTrue(logical)
                logical[-1] += line[1:]
            else:
                logical.append(line)
        self.assertEqual(logical.count(b"BEGIN:VEVENT"), 1)
        self.assertEqual(logical.count(b"END:VEVENT"), 1)
        inside = logical[logical.index(b"BEGIN:VEVENT") + 1:logical.index(b"END:VEVENT")]
        pairs = [line.decode("utf-8").split(":", 1) for line in inside]
        self.assertEqual(len(pairs), len({key for key, _ in pairs}))
        return dict(pairs)

    def download(self, invitation):
        response = self.client.get(reverse("meeting_invitation_download", args=[invitation.pk, "ics"]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/calendar; charset=utf-8")
        self.assertEqual(response["Content-Disposition"],
                         f'attachment; filename="sitzung-{self.meeting.pk}-r{invitation.revision}.ics"')
        return response.content

    def sign_in_as(self, user, context):
        self.client.force_login(user)
        session = self.client.session
        session["context_id"] = str(context.pk)
        session.save()

    def test_revision_sequence_on_frozen_personal_and_planning_exports(self):
        title = "Ratssitzung, Teil 1; " + "Öffentliche Beratung " * 5
        location = "Ratssaal, Südflügel; Tür 2"
        self.meeting.title = title
        self.meeting.location = location
        self.meeting.save(update_fields=["title", "location"])
        self.item()
        first = self.invite()
        old_bytes = self.download(first)
        self.assertEqual(self.properties(old_bytes)["SEQUENCE"], "0")
        original_snapshot, original_digest = deepcopy(first.snapshot), first.digest

        self.meeting.refresh_from_db()
        new_start = self.meeting.starts_at + timezone.timedelta(days=2)
        new_end = self.meeting.ends_at + timezone.timedelta(days=2)
        amendment = MeetingAmendment.objects.create(
            meeting=self.meeting, base_version=self.meeting.version, kind="reschedule",
            reason="Fiktiver genehmigter Terminwechsel", requested_by=self.clerk,
            data={"starts_at": new_start.isoformat(), "ends_at": new_end.isoformat()},
        )
        approve_amendment(self.h, amendment.pk, "Fiktive Feststellung dokumentiert")
        self.meeting.refresh_from_db()
        second = issue(self.c, self.meeting.pk, self.meeting.version, "Genehmigter Terminwechsel")
        self.meeting.refresh_from_db()
        third = issue(self.c, self.meeting.pk, self.meeting.version, "Erneute Einladung ohne Terminwechsel")
        self.assertEqual([x.revision for x in (first, second, third)], [1, 2, 3])
        self.assertEqual(self.download(first), old_bytes)
        self.assertNotEqual(first.snapshot["starts_at"], second.snapshot["starts_at"])
        self.assertEqual(second.snapshot["starts_at"], third.snapshot["starts_at"])
        self.assertNotEqual(second.snapshot["version"], third.snapshot["version"])

        baseline = {x.pk: (deepcopy(x.snapshot), x.digest) for x in (first, second, third)}
        deliveries_before = list(InvitationDelivery.objects.filter(
            invitation__in=(first, second, third)).order_by("pk")
            .values("pk", "snapshot", "seen_at", "delivered_at", "attempts"))
        # Personal member uses his existing frozen recipient snapshot; a clerk
        # created after issuance is an authorized planner without a delivery.
        late = User.objects.create_user(username="late-planner", email="late@example.invalid")
        late_context = Membership.objects.create(user=late, organization=self.org, role="clerk")
        self.assertFalse(InvitationDelivery.objects.filter(user=late).exists())
        self.sign_in_as(self.member, self.m)
        personal = [self.download(x) for x in (first, second, third)]
        self.sign_in_as(late, late_context)
        planning = [self.download(x) for x in (first, second, third)]
        self.assertEqual(personal, planning)
        self.assertEqual(personal[0], old_bytes)
        for position, (invitation, content) in enumerate(zip((first, second, third), planning)):
            with self.subTest(revision=invitation.revision):
                self.assertIn(b"\r\n ", content)  # Unicode summary really folds.
                properties = self.properties(content)
                self.assertEqual(properties["UID"], f"{self.meeting.pk}@beschlussmanufaktur")
                self.assertEqual(properties["SEQUENCE"], str(position))
                self.assertEqual(properties["DTSTART"], utc(invitation.snapshot["starts_at"]))
                self.assertEqual(properties["DTEND"], utc(invitation.snapshot["ends_at"]))
                self.assertEqual(properties["SUMMARY"], title.replace(",", r"\,").replace(";", r"\;"))
                self.assertEqual(properties["LOCATION"], location.replace(",", r"\,").replace(";", r"\;"))
                invitation.refresh_from_db()
                self.assertEqual((invitation.snapshot, invitation.digest), baseline[invitation.pk])
        first.refresh_from_db()
        self.assertEqual(first.snapshot, original_snapshot)
        self.assertEqual(first.digest, original_digest)
        self.assertEqual(list(InvitationDelivery.objects.filter(
            invitation__in=(first, second, third)).order_by("pk")
            .values("pk", "snapshot", "seen_at", "delivered_at", "attempts")), deliveries_before)

    def test_legacy_record_without_letter_uses_archive_revision(self):
        self.item()
        first = self.invite()
        snapshot = deepcopy(first.snapshot)
        snapshot.pop("letter")
        legacy = MeetingInvitation.objects.create(
            meeting=self.meeting, revision=7, snapshot=snapshot,
            digest=hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest(),
            reason="Synthetische Altversion", issued_by=self.clerk,
        )
        content = self.download(legacy)
        self.assertEqual(self.properties(content)["SEQUENCE"], "6")
        self.assertEqual(self.properties(content)["UID"], f"{self.meeting.pk}@beschlussmanufaktur")
        self.assertEqual(self.properties(calendar(snapshot))["SEQUENCE"], "0")
        legacy.refresh_from_db()
        self.assertNotIn("letter", legacy.snapshot)
        self.assertEqual(legacy.revision, 7)

    def test_direct_helper_uses_revision_not_meeting_version_or_download_time(self):
        self.item()
        snap = deepcopy(self.invite().snapshot)
        snap["version"] = 100
        snap["letter"]["revision"] = 4
        self.assertEqual(self.properties(calendar(snap))["SEQUENCE"], "3")
        self.assertEqual(self.properties(calendar(snap, revision=9))["SEQUENCE"], "8")
        self.assertEqual(self.properties(calendar(snap, revision=2**31))["SEQUENCE"], str(2**31 - 1))
        for invalid in (False, True, 0, -1, "2", 2.5, 2**31 + 1):
            with self.subTest(invalid=invalid), self.assertRaises(ValidationError):
                calendar(snap, revision=invalid)
