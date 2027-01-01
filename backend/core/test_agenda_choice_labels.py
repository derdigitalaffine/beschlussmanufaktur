from django.conf import settings
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from .models import (
    AccessGrant, AgendaItem, AuditEvent, Consultation, Meeting, Organization,
    RegistryRecord, Template, TemplateKind, TemplateParticipant,
)
from .test_meetings import MeetingFixture


@override_settings(SERVER_ROLE="internal")
class AgendaChoiceLabelTests(MeetingFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.client = Client(enforce_csrf_checks=True)
        self.client.force_login(self.chair)
        session = self.client.session
        session["context_id"] = str(self.h.pk)
        session.save()
        self.new_url = reverse("meeting_agenda_new", args=[self.meeting.pk])

    def top(self, title, position, public=True, **kwargs):
        return AgendaItem.objects.create(
            meeting=self.meeting, title=title, position=position, public=public,
            public_title="" if public else "Nichtöffentliche Angelegenheit",
            proposed_by=self.clerk, **kwargs,
        )

    def assert_option(self, response, obj, label, selected=False):
        option = f'<option value="{obj.pk}"{" selected" if selected else ""}>{label}</option>'
        self.assertContains(response, option, html=True)

    def test_parent_choices_match_visible_numbering_even_when_editing_first_item(self):
        first = self.top("Erster öffentlicher TOP", 10)
        second = self.top("Gleichstand A", 40)
        third = self.top("Gleichstand B", 40)
        ordered = sorted([second, third], key=lambda item: str(item.pk))
        private = self.top("Vertraulicher Planungsgegenstand", 5, False)
        private_second = self.top("Weiterer nichtöffentlicher TOP", 99, False)
        removed = self.top("Entfernter TOP", 1, removed=True)
        other_meeting = Meeting.objects.create(
            organization=self.org, committee=self.committee, title="Andere Sitzung",
            starts_at=self.meeting.starts_at, ends_at=self.meeting.ends_at,
            chair=self.chair, scribe=self.clerk, created_by=self.clerk, statutory_count=13,
        )
        external_top = AgendaItem.objects.create(
            meeting=other_meeting, title="Fremder TOP", position=1, proposed_by=self.clerk,
        )
        edit_url = reverse("meeting_agenda_edit", args=[self.meeting.pk, first.pk])
        before = (self.meeting.version, AgendaItem.objects.count(), AuditEvent.objects.count())
        new = self.client.get(self.new_url)
        self.assert_option(new, first, "TOP 1 ÖS · Öffentlicher Teil · Erster öffentlicher TOP")
        for url in (self.new_url, edit_url):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            for i, item in enumerate(ordered, 2):
                self.assert_option(response, item, f"TOP {i} ÖS · Öffentlicher Teil · {item.title}")
            self.assert_option(response, private, "TOP 1 NÖS · Nichtöffentlicher Teil · Vertraulicher Planungsgegenstand")
            self.assert_option(response, private_second, "TOP 2 NÖS · Nichtöffentlicher Teil · Weiterer nichtöffentlicher TOP")
            self.assertNotContains(response, f'value="{removed.pk}"')
            self.assertNotContains(response, f'value="{external_top.pk}"')
            if url == edit_url:
                self.assertNotContains(response, f'value="{first.pk}"')
            detail = self.client.get(reverse("meeting_detail", args=[self.meeting.pk]))
            for label in ("TOP 1 ÖS", "TOP 2 ÖS", "TOP 3 ÖS", "TOP 1 NÖS", "TOP 2 NÖS"):
                self.assertContains(detail, label)
        self.meeting.refresh_from_db()
        self.assertEqual((self.meeting.version, AgendaItem.objects.count(), AuditEvent.objects.count()), before)

    def test_single_part_and_actual_template_choices_keep_existing_uuid_and_save_contract(self):
        parent = self.top("Übergeordneter Gegenstand", 8)
        kind = TemplateKind.objects.create(organization=self.org, name="Beschlussvorlage")
        def template(**kwargs):
            attrs = dict(organization=self.org, kind=kind, author=self.clerk,
                         subject="Gleicher Betreff", state="ready", classification="restricted",
                         markdown="Synthetische Unterlage")
            attrs.update(kwargs)
            return Template.objects.create(**attrs)
        first = template(number="2027/01", reference="Bau & 1", version=3)
        second = template(number="2027/02", version=5)
        unnumbered = template(version=2)
        hidden = template(number="2027/99")
        draft = template(number="2027/88", state="draft")
        for obj in (first, second, unnumbered, draft):
            TemplateParticipant.objects.create(template=obj, membership=self.h, actions=["read"])
        other = Organization.objects.create(name="Fiktive Nachbargemeinde", kind="municipality")
        other_kind = TemplateKind.objects.create(organization=other, name="Mitteilung")
        cross = template(organization=other, kind=other_kind, number="X/01", classification="committee")
        Consultation.objects.create(template=cross, committee=self.committee)
        AccessGrant.objects.create(
            organization=self.org, membership=self.h, resource_kind="registry",
            resource_id=self.committee.pk, actions=["read"], reason="Fiktive Gremienleseberechtigung",
        )
        response = self.client.get(self.new_url)
        self.assert_option(response, parent, "TOP 1 · Öffentlicher Teil · Übergeordneter Gegenstand")
        self.assert_option(response, first,
            f"Gleicher Betreff · {self.org.name} · Beschlussvorlage · 2027/01 · Fassung 3 · Eingeschränkter Personenkreis · AZ Bau &amp; 1")
        self.assert_option(response, second,
            f"Gleicher Betreff · {self.org.name} · Beschlussvorlage · 2027/02 · Fassung 5 · Eingeschränkter Personenkreis")
        self.assert_option(response, unnumbered,
            f"Gleicher Betreff · {self.org.name} · Beschlussvorlage · Ohne Vorlagennummer · Fassung 2 · Eingeschränkter Personenkreis")
        self.assert_option(response, cross,
            "Gleicher Betreff · Fiktive Nachbargemeinde · Mitteilung · X/01 · Fassung 1 · Gremienkreis")
        self.assertNotContains(response, f'value="{hidden.pk}"')
        self.assertNotContains(response, "2027/99")
        self.assertNotContains(response, f'value="{draft.pk}"')
        self.assertNotContains(response, "2027/88")
        token = self.client.cookies[settings.CSRF_COOKIE_NAME].value
        data = {"expected_version": self.meeting.version, "position": 60,
                "parent": str(parent.pk), "title": "Neuer Unterpunkt",
                "public_title": "", "public": "on", "template": str(first.pk),
                "markdown": "Eigene Unterlage", "estimated_minutes": 15,
                "csrfmiddlewaretoken": token}
        posted = self.client.post(self.new_url, data)
        self.assertEqual(posted.status_code, 302)
        item = self.meeting.items.get(title="Neuer Unterpunkt")
        self.assertEqual(item.parent_id, parent.pk)
        self.assertEqual(item.template_id, first.pk)
        self.assertEqual(item.position, 60)
        self.assertEqual(item.markdown, "Eigene Unterlage")
        self.meeting.refresh_from_db()
        self.assertEqual(self.meeting.version, 2)
        self.assertTrue(AuditEvent.objects.filter(action="agenda.saved", object_id=str(item.pk)).exists())
        edit = self.client.get(reverse("meeting_agenda_edit", args=[self.meeting.pk, item.pk]))
        self.assert_option(edit, parent, "TOP 1 · Öffentlicher Teil · Übergeordneter Gegenstand", selected=True)
        self.assert_option(edit, first,
            f"Gleicher Betreff · {self.org.name} · Beschlussvorlage · 2027/01 · Fassung 3 · Eingeschränkter Personenkreis · AZ Bau &amp; 1", selected=True)
        self.assertNotContains(edit, f'value="{item.pk}"')
        data["template"] = str(hidden.pk)
        data["expected_version"] = self.meeting.version
        data["title"] = "Unzulässige Zuordnung"
        invalid = self.client.post(self.new_url, data)
        self.assertEqual(invalid.status_code, 200)
        self.assertTrue(invalid.context["form"]["template"].errors)
        self.assertFalse(self.meeting.items.filter(title="Unzulässige Zuordnung").exists())
        self.meeting.refresh_from_db()
        self.assertEqual(self.meeting.version, 2)
