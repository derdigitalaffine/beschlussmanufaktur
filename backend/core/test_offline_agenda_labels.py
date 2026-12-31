from django.test import TestCase
from django.urls import reverse

from .models import AgendaItem, MeetingGuest
from .test_meetings import MeetingFixture


class OfflineAgendaLabelsTests(MeetingFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.a = self.add("Gleicher Betreff", 2)
        self.b = self.add("Gleicher Betreff", 6, public=False)
        self.c_item = self.add("Zweiter öffentlicher Betreff", 9)
        self.d = self.add("Zweiter nichtöffentlicher Betreff", 11, public=False)
        self.add("Entfernter Testpunkt", 1, removed=True)

    def add(self, title, position, *, public=True, removed=False):
        return AgendaItem.objects.create(
            meeting=self.meeting, title=title, position=position,
            public=public, removed=removed, proposed_by=self.clerk,
            public_title="" if public else "Nichtöffentliche Angelegenheit",
        )

    def prepare(self):
        response = self.client.post(reverse("offline_prepare", args=[self.meeting.pk]), {"hours": 48})
        self.assertEqual(response.status_code, 200)
        return response.json()["meeting"]["items"]

    def test_mixed_prepared_snapshot_retains_separate_label_and_original_id_position(self):
        self.invite()
        rows = self.prepare()
        self.assertEqual(
            {row["id"]: (row["position"], row["display_label"]) for row in rows},
            {
                str(self.a.pk): (2, "TOP 1 ÖS"),
                str(self.b.pk): (6, "TOP 1 NÖS"),
                str(self.c_item.pk): (9, "TOP 2 ÖS"),
                str(self.d.pk): (11, "TOP 2 NÖS"),
            },
        )

    def test_public_only_guest_preparation_has_public_items_without_private_signifier(self):
        MeetingGuest.objects.create(meeting=self.meeting, membership=self.m,
                                    expires_at=self.meeting.ends_at, private=False)
        # Normal public-only guest role, rather than a full council mandate.
        self.member.mandate_set.all().delete()
        self.invite()
        self.client.force_login(self.member)
        session = self.client.session
        session["context_id"] = str(self.m.pk)
        session.save()
        rows = self.prepare()
        self.assertEqual(
            {row["id"]: (row["position"], row["display_label"]) for row in rows},
            {str(self.a.pk): (2, "TOP 1"), str(self.c_item.pk): (9, "TOP 2")},
        )
        self.assertTrue(all(row["public"] for row in rows))
