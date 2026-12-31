"""Actual template detail: existing attachment actions and consultation planning."""
import re
from uuid import uuid4

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape

from .models import (
    AccessGrant, Attachment, AuditEvent, Consultation, Membership, Organization,
    RegistryRecord, Template, TemplateKind, User,
)


@override_settings(SERVER_ROLE="internal")
class TemplateConsultationAttachmentUITests(TestCase):
    def setUp(self):
        org = Organization.objects.create(name="Fiktive Gemeinde", kind="municipality")
        self.owner = User.objects.create_user(username="synthetic-detail-owner", email="detail-owner@example.invalid")
        self.reader = User.objects.create_user(username="synthetic-detail-reader", email="detail-reader@example.invalid")
        self.owner_context = Membership.objects.create(user=self.owner, organization=org, role="author")
        self.reader_context = Membership.objects.create(user=self.reader, organization=org, role="member")
        kind = TemplateKind.objects.create(organization=org, name="Fiktive Vorlagenart")
        self.obj = Template.objects.create(
            organization=org, kind=kind, author=self.owner,
            subject="Fiktive Vorlage", markdown="Fiktiver Text", version=7,
        )
        AccessGrant.objects.create(
            organization=org, membership=self.reader_context, resource_kind="template",
            resource_id=self.obj.pk, actions=["read"], reason="Fiktive Testzuweisung",
        )
        self.committee = RegistryRecord.objects.create(organization=org, kind="committee", name="Fiktiver Rat")
        self.url = reverse("template_detail", args=[self.obj.pk])

    def sign_in(self, user, context):
        self.client.force_login(user)
        session = self.client.session
        session["context_id"] = str(context.pk)
        session.save()

    def attachment(self, checked, public, removed=False):
        return Attachment.objects.create(
            template=self.obj, name="Gleicher Plan & Anlage.pdf",
            file=f"attachments/synthetic-{uuid4()}.pdf", digest="a" * 64,
            size=2048, media_type="application/pdf", checked=checked, public=public,
            removed_at=timezone.now() if removed else None,
        )

    def snapshot(self):
        return (
            list(Attachment.objects.order_by("pk").values("pk", "checked", "public", "removed_at")),
            list(Consultation.objects.order_by("pk").values("pk", "position", "public", "deciding", "may_amend", "amendment")),
            Template.objects.get(pk=self.obj.pk).version, AuditEvent.objects.count(),
        )

    def section(self, response, section_id):
        html = response.content.decode(response.charset)
        return re.search(r'<section[^>]*id="' + section_id + r'"[^>]*>(.*?)</section>', html, re.DOTALL).group(1)

    def test_attachment_names_and_existing_post_values_in_editor_and_reader(self):
        active = [self.attachment(True, False), self.attachment(False, True)]
        removed = self.attachment(False, False, removed=True)
        before = self.snapshot()
        for user, context, edit in (
            (self.owner, self.owner_context, True), (self.reader, self.reader_context, False),
        ):
            with self.subTest(edit=edit):
                self.sign_in(user, context)
                response = self.client.get(self.url)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.context["can_edit"], edit)
                rows = list(response.context["attachments"])
                self.assertEqual({a.pk for a in rows}, {a.pk for a in active})
                section = self.section(response, "anlagen")
                self.assertNotIn(reverse("attachment_download", args=[removed.pk]), section)
                for i, a in enumerate(rows, 1):
                    name = f"{escape(a.name)} · Anlage {i}"
                    self.assertIn(f'<h3 class="template-attachment-position">Anlage {i}</h3>', section)
                    download = reverse("attachment_download", args=[a.pk])
                    self.assertEqual(section.count(f'href="{download}"'), 1)
                    self.assertIn(f'aria-label="Herunterladen: {name}"', section)
                    action = reverse("attachment_change", args=[a.pk])
                    if edit:
                        match = re.search(r'<form method="post" action="' + re.escape(action) + r'">(.*?)</form>', section, re.DOTALL)
                        self.assertIsNotNone(match)
                        form = match.group(1)
                        self.assertIn('name="expected_version" value="7"', form)
                        self.assertEqual(form.count('name="csrfmiddlewaretoken"'), 1)
                        self.assertIn(f'name="action" value="status" aria-label="Status speichern: {name}"', form)
                        self.assertIn(f'name="action" value="remove" aria-label="Aus neuer Fassung entfernen: {name}"', form)
                        self.assertEqual(bool(re.search(r'name="checked" checked', form)), a.checked)
                        self.assertEqual(bool(re.search(r'name="public" checked', form)), a.public)
                        self.assertIn(f'Anlage bearbeiten<span class="visually-hidden">: {name}</span>', section)
                    else:
                        self.assertNotIn(action, section)
                        self.assertNotIn('name="action" value="remove"', section)
                self.assertIn("Inhalt geprüft", section)
                self.assertIn("Inhalt ungeprüft", section)
                self.assertIn("Für Veröffentlichung vorgesehen", section)
                self.assertIn("Geschützt", section)
                self.assertEqual(self.snapshot(), before)

    def test_consultation_saved_positions_planning_and_existing_actions(self):
        rows = [
            Consultation.objects.create(template=self.obj, committee=self.committee, position=5,
                                        deciding=True, public=False, may_amend=True,
                                        amendment="Fiktive Ergänzung <eins>\nZweite Zeile " + "x" * 500),
            Consultation.objects.create(template=self.obj, committee=self.committee, position=2,
                                        deciding=False, public=True, may_amend=False),
            Consultation.objects.create(template=self.obj, committee=self.committee, position=5,
                                        deciding=False, public=True, may_amend=True),
        ]
        before = self.snapshot()
        expected = sorted(rows, key=lambda x: (x.position, str(x.pk)))
        for user, context, edit in (
            (self.owner, self.owner_context, True), (self.reader, self.reader_context, False),
        ):
            with self.subTest(edit=edit):
                self.sign_in(user, context)
                response = self.client.get(self.url)
                self.assertEqual(response.status_code, 200)
                section = self.section(response, "beratungsfolge")
                self.assertIn('class="template-consultation-list" role="list"', section)
                self.assertEqual([x.pk for x in response.context["consultations"]], [x.pk for x in expected])
                self.assertEqual(re.findall(r'<h3>Position (\d+) · Fiktiver Rat</h3>', section), ["2", "5", "5"])
                self.assertEqual(section.count("Nichtöffentliche Beratung vorgesehen"), 1)
                # 'Öffentliche' upper-case is distinct from 'Nichtöffentliche'.
                self.assertEqual(section.count("Öffentliche Beratung vorgesehen"), 2)
                self.assertEqual(section.count("Keine lokale Ergänzung vermerkt."), 2)
                self.assertIn("Fiktive Ergänzung &lt;eins&gt;<br>Zweite Zeile", section)
                for i, row in enumerate(expected, 1):
                    action = reverse("consultation_amendment", args=[row.pk])
                    if row.may_amend:
                        self.assertEqual(section.count(f'href="{action}"'), 1)
                        self.assertIn(f'aria-label="Lokale Ergänzung: Fiktiver Rat · Position {row.position} · Eintrag {i}"', section)
                    else:
                        self.assertNotIn(action, section)
                add = reverse("template_consultation", args=[self.obj.pk])
                if edit:
                    self.assertEqual(section.count(f'action="{add}"'), 1)
                    self.assertIn('name="expected_version" value="7"', section)
                    for name in ("committee", "position", "deciding", "public", "may_amend", "csrfmiddlewaretoken"):
                        self.assertIn(f'name="{name}"', section)
                else:
                    self.assertNotIn(add, section)
                self.assertEqual(self.snapshot(), before)

    def test_empty_sections_explain_absence_without_new_actions_for_reader(self):
        self.sign_in(self.reader, self.reader_context)
        before = self.snapshot()
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Keine Anlagen vorhanden.")
        self.assertContains(response, "Es ist noch keine Beratungsfolge vermerkt.")
        self.assertNotContains(response, reverse("template_consultation", args=[self.obj.pk]))
        self.assertEqual(self.snapshot(), before)
