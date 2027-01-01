"""Native amendment presentation on the real authenticated meeting detail."""
import json
import re
from uuid import uuid4

from django.test import TestCase
from django.urls import reverse
from django.utils.html import escape

from .models import AuditEvent, Meeting, MeetingAmendment, MeetingInvitation
from .test_meetings import MeetingFixture


class MeetingAmendmentOrientationTests(MeetingFixture, TestCase):
    def changes(self):
        item = self.item()
        self.invite()
        self.meeting.refresh_from_db()
        version = self.meeting.version
        template = str(uuid4())
        nested = {"Hinweis": ["Historischer Wert <mark> &", False, 0, None], "Unbekannt": {"x": "y"}}
        payloads = [
            ("correction", version, "pending", {
                "title": "Berichtigter fiktiver Titel <b> &",
                "public_title": "",
                "public": False,
                "position": 0,
                "markdown": "Fiktiver Originaltext\n" + "LangerText" * 140,
                "item_id": str(item.pk),
                "template_id": None,
                "starts_at": None,
                "ends_at": None,
                "Historisches <Feld>": nested,
            }),
            ("urgent", version, "pending", {"title": "Fiktiver neuer Gegenstand", "public": True, "position": 2}),
            ("attachment", version, "pending", {"item_id": str(item.pk), "template_id": template}),
            ("remove", version - 1, "pending", {"item_id": str(item.pk)}),
            ("reschedule", version - 1, "approved", {
                "starts_at": "2027-01-15T13:15:00+01:00",
                "ends_at": "2027-01-15T14:15:00+01:00",
            }),
            ("correction", version - 1, "approved", ["Alte Liste <u>", {"Wert": 0}]),
        ]
        rows = [
            MeetingAmendment.objects.create(meeting=self.meeting, kind=kind, base_version=base, state=state,
                reason=f"Fiktiver Nachtragsgrund {index}", data=data, requested_by=self.clerk)
            for index, (kind, base, state, data) in enumerate(payloads, 1)
        ]
        return rows, template, nested

    def snapshot(self):
        return (
            list(Meeting.objects.filter(pk=self.meeting.pk).values()),
            list(MeetingAmendment.objects.filter(meeting=self.meeting).order_by("pk").values()),
            list(MeetingInvitation.objects.filter(meeting=self.meeting).order_by("pk").values()),
            list(AuditEvent.objects.order_by("pk").values()),
        )

    def login(self, user, context):
        self.client.force_login(user)
        session = self.client.session
        session["context_id"] = str(context.pk)
        session.save()

    def detail(self):
        return self.client.get(reverse("meeting_detail", args=[self.meeting.pk]))

    def assert_payload(self, response, rows, template, nested):
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'class="meeting-amendment-values"', count=6)
        for label in (
            "Neuer / berichtigter Titel", "Bekanntmachungstitel", "Öffentlicher Gegenstand (gespeicherte Angabe)",
            "Reihenfolge im Sitzungsteil", "Unterlage zu neuem Gegenstand (Markdown-Text)",
            "Betroffener TOP (gespeicherte ID)", "Zusätzliche Vorlagenfassung (gespeicherte ID)",
            "Neuer Beginn (gespeicherte Zeit)", "Neues Ende (gespeicherte Zeit)",
        ):
            self.assertContains(response, f"<dt>{label}</dt>")
        for value in ("Leerer Text", "Ja", "Nein", "0", "Nicht erfasst (null)", template, "2027-01-15T13:15:00+01:00",
                      "2027-01-15T14:15:00+01:00", str(rows[0].data["item_id"])):
            self.assertContains(response, f"<dd>{value}</dd>")
        self.assertContains(response, str(escape("Berichtigter fiktiver Titel <b> &")))
        self.assertNotContains(response, "Berichtigter fiktiver Titel <b>")
        self.assertContains(response, "Fiktiver Originaltext\n" + "LangerText" * 140)
        self.assertContains(response, str(escape("Gespeichertes Feld: Historisches <Feld>")))
        self.assertContains(response, str(escape(json.dumps(nested, ensure_ascii=False, indent=2))))
        self.assertContains(response, str(escape(json.dumps(rows[-1].data, ensure_ascii=False, indent=2))))
        self.assertContains(response, "<dt>Gespeicherte Änderung</dt>")
        html = response.content.decode(response.charset)
        cards = re.findall(r'<article class="ui-panel ui-panel--padded meeting-amendment">(.*?)</article>', html, re.DOTALL)
        self.assertEqual(len(cards), 6)
        # Position is explicitly the existing displayed list order, not a stored ID.
        for index, (card, row) in enumerate(zip(cards, response.context["amendments"]), 1):
            self.assertIn(f"Nachtrag {index} · Ausgangsfassung {row.base_version}", card)
            self.assertIn(f"Erfasste Änderung anzeigen · Nachtrag {index}", card)
            self.assertIn(row.reason, card)
        return cards

    def test_planner_and_chair_read_complete_payload_and_only_chair_offers_current_actions(self):
        rows, template, nested = self.changes()
        before = self.snapshot()
        clerk = self.detail()
        self.assert_payload(clerk, rows, template, nested)
        self.assertNotContains(clerk, "Nachtrag ausdrücklich genehmigen")
        self.assertEqual(self.snapshot(), before)
        self.login(self.chair, self.h)
        chair = self.detail()
        cards = self.assert_payload(chair, rows, template, nested)
        self.assertContains(chair, "Nachtrag ausdrücklich genehmigen", count=3)
        for index, (card, row) in enumerate(zip(cards, chair.context["amendments"]), 1):
            action = reverse("meeting_amendment_approve", args=[row.pk])
            if row.state == "pending" and row.base_version == self.meeting.version:
                self.assertIn(f'action="{action}"', card)
                self.assertIn('name="csrfmiddlewaretoken"', card)
                self.assertIn('name="decision_record" maxlength="1000" required', card)
                self.assertIn(f"Nachtrag ausdrücklich genehmigen · Nachtrag {index}", card)
                self.assertIn(f"rechtliche Grundlage · Nachtrag {index}", card)
            else:
                self.assertNotIn(f'action="{action}"', card)
        self.assertEqual(self.snapshot(), before)

    def test_member_does_not_receive_existing_restricted_amendment_data(self):
        rows, _, _ = self.changes()
        before = self.snapshot()
        self.login(self.member, self.m)
        response = self.detail()
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'class="meeting-amendment-values"')
        self.assertNotContains(response, "Fiktiver Nachtragsgrund")
        self.assertNotContains(response, "Historisches &lt;Feld&gt;")
        self.assertNotContains(response, "Nachtrag ausdrücklich genehmigen")
        for row in rows:
            self.assertNotContains(response, reverse("meeting_amendment_approve", args=[row.pk]))
        self.assertEqual(self.snapshot(), before)
