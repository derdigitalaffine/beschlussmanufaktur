from django.test import TestCase
from django.urls import reverse

from .agenda_numbering import display_label
from .meeting_transfer import public_meetings
from .meetings_service import meeting_snapshot
from .minutes_service import generated
from .models import AgendaItem, InvitationDelivery, MeetingGuest
from .test_meetings import MeetingFixture


class AgendaNumberingTests(MeetingFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.a = self.add("Verkehrsplanung", 2)
        self.b = self.add("Vertraulicher Betreff A", 6, public=False)
        self.c_item = self.add("Finanzplanung", 9)
        self.d = self.add("Vertraulicher Betreff B", 10, public=False)
        self.add("Abgesetzt", 1, removed=True)

    def add(self, title, position, *, public=True, removed=False):
        return AgendaItem.objects.create(meeting=self.meeting, title=title,
            public_title="" if public else "Personalangelegenheit",
            public=public, removed=removed, position=position, proposed_by=self.clerk)

    def test_scoped_counts_frozen_in_invitations_and_public_notice_stays_redacted(self):
        before = meeting_snapshot(self.meeting, self.c)
        labels = {row["id"]: row["display_label"] for row in before["items"]}
        self.assertEqual(labels, {
            str(self.a.pk): "TOP 1 ÖS", str(self.b.pk): "TOP 1 NÖS",
            str(self.c_item.pk): "TOP 2 ÖS", str(self.d.pk): "TOP 2 NÖS",
        })
        invitation = self.invite()
        self.meeting.public_enabled = True
        self.meeting.save(update_fields=["public_enabled"])
        self.assertEqual(invitation.snapshot["items"], before["items"])
        self.assertEqual(invitation.snapshot["letter"]["layout"], "din5008-b")
        public = public_meetings([self.org.pk])[0]["body"]
        self.assertIn("TOP 1 ÖS Verkehrsplanung", public)
        self.assertIn("TOP 2 ÖS Finanzplanung", public)
        self.assertIn("TOP 1 NÖS Personalangelegenheit", public)
        self.assertIn("TOP 2 NÖS Personalangelegenheit", public)
        self.assertNotIn("Vertraulicher Betreff", public)
        self.assertNotIn("Abgesetzt", public)

        # A newer working flag may not substitute a private snapshot title.
        self.b.public = True
        self.b.public_title = ""
        self.b.save(update_fields=["public", "public_title"])
        changed = public_meetings([self.org.pk])[0]["body"]
        self.assertIn("TOP 1 NÖS Nichtöffentliche Angelegenheit", changed)
        self.assertNotIn("Vertraulicher Betreff A", changed)

        self.a.position = 12
        self.a.save(update_fields=["position"])
        invitation.refresh_from_db()
        self.assertEqual(invitation.snapshot["items"], before["items"])
        self.assertEqual(display_label({"position": 6}), "TOP 6")

    def test_grouped_detail_preview_item_and_live_show_matching_numbers(self):
        detail = self.client.get(reverse("meeting_detail", args=[self.meeting.pk]))
        for marker in ("Öffentlicher Teil", "Nichtöffentlicher Teil",
                       "TOP 1 ÖS · Verkehrsplanung", "TOP 1 NÖS · Vertraulicher Betreff A"):
            self.assertContains(detail, marker, html=False)
        self.assertLess(detail.content.index(b"Finanzplanung"), detail.content.index(b"Vertraulicher Betreff A"))
        preview = self.client.get(reverse("meeting_invite", args=[self.meeting.pk]))
        self.assertContains(preview, "TOP 2 NÖS · Vertraulicher Betreff B")
        detail_b = self.client.get(reverse("meeting_agenda_read", args=[self.meeting.pk, self.b.pk]))
        self.assertContains(detail_b, "TOP 1 NÖS · Vertraulicher Betreff A")
        self.meeting.active_item = self.b
        self.meeting.save(update_fields=["active_item"])
        live = self.client.get(reverse("live_workspace", args=[self.meeting.pk]))
        self.assertContains(live, "<h2>TOP 1 NÖS · Vertraulicher Betreff A</h2>", html=True)
        self.assertContains(live, reverse("meeting_agenda_read", args=[self.meeting.pk, self.a.pk]))
        self.assertNotContains(live, "TOP 6 ·")
        self.assertIn("## TOP 2 ÖS · Finanzplanung", generated(self.meeting))
        self.assertIn("## TOP 1 NÖS · Vertraulicher Betreff A", generated(self.meeting))

    def test_public_only_guest_gets_no_private_part_or_signifier(self):
        self.member.first_name = "Eva"
        self.member.last_name = "Muster"
        self.member.save(update_fields=["first_name", "last_name"])
        MeetingGuest.objects.create(meeting=self.meeting, membership=self.m,
                                    expires_at=self.meeting.ends_at, private=False)
        # Keep this user a public-only guest after issuing the invitation.
        self.member.mandate_set.all().delete()
        invitation = self.invite()
        delivery = InvitationDelivery.objects.get(invitation=invitation, user=self.member)
        self.assertEqual([row["display_label"] for row in delivery.snapshot["items"]], ["TOP 1", "TOP 2"])
        self.assertEqual(delivery.snapshot["letter"]["recipient_name"], "Eva Muster")
        self.assertNotIn("recipient_name", invitation.snapshot["letter"])
        self.assertNotIn("Vertraulicher Betreff", str(delivery.snapshot))
        self.client.force_login(self.member)
        session = self.client.session
        session["context_id"] = str(self.m.pk)
        session.save()
        for route in ("meeting_detail", "live_workspace"):
            response = self.client.get(reverse(route, args=[self.meeting.pk]))
            self.assertContains(response, "TOP 2 · ")
            self.assertNotContains(response, "Nichtöffentlicher Teil")
            self.assertNotContains(response, "Vertraulicher Betreff")
        self.assertEqual(self.client.get(reverse("meeting_agenda_read", args=[self.meeting.pk, self.b.pk])).status_code, 404)
