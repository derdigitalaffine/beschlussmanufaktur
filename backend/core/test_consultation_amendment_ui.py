"""Authenticated native amendment workflow, preserving the existing write contract."""
from django.test import Client, TestCase
from django.conf import settings
from django.urls import reverse

from .models import (
    AccessGrant, AuditEvent, Consultation, Membership, Organization, RegistryRecord,
    Template, TemplateKind, TemplateVersion, User,
)
from .templates_service import archive


class ConsultationAmendmentUITests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Fiktive Gemeinde", kind="municipality")
        self.clerk = User.objects.create_user(username="synthetic-amendment-clerk", email="amendment-clerk@example.invalid")
        self.chair = User.objects.create_user(username="synthetic-amendment-chair", email="amendment-chair@example.invalid")
        self.clerk_context = Membership.objects.create(organization=self.org, user=self.clerk, role="clerk")
        self.chair_context = Membership.objects.create(organization=self.org, user=self.chair, role="chair")
        kind = TemplateKind.objects.create(organization=self.org, name="Fiktive Vorlagenart")
        committee = RegistryRecord.objects.create(organization=self.org, kind="committee",
            name="Fiktives Gremium für Ergänzung")
        self.source = Template.objects.create(organization=self.org, kind=kind, author=self.clerk,
            subject="Fiktive Ausgangsvorlage", number="2027/41", markdown="Originalwortlaut",
            public_markdown="Unveränderter öffentlicher Testtext", state="draft", version=3)
        self.consultation = Consultation.objects.create(template=self.source, committee=committee,
            position=1, may_amend=True, amendment="Bisherige lokale Ergänzung", version=4)
        self.other = Consultation.objects.create(template=self.source, committee=committee,
            position=2, may_amend=True, amendment="Andere lokale Ergänzung", version=7)
        archive(self.source, self.clerk, "Fiktiver Archivstand")
        self.url = reverse("consultation_amendment", args=[self.consultation.pk])
        self.detail = reverse("template_detail", args=[self.source.pk]) + "#beratungsfolge"

    def login(self, user, context):
        self.client = Client(enforce_csrf_checks=True)
        self.client.force_login(user)
        session = self.client.session
        session["context_id"] = str(context.pk)
        session.save()

    def stored_source(self):
        return (
            Template.objects.get(pk=self.source.pk).__dict__.copy() | {"_state": None},
            list(TemplateVersion.objects.filter(template=self.source).order_by("version").values()),
            list(Consultation.objects.filter(pk=self.other.pk).values()),
        )

    def stored(self):
        return self.stored_source(), list(Consultation.objects.filter(pk=self.consultation.pk).values()), list(AuditEvent.objects.order_by("pk").values())

    def form_page(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Gremienbezogene Ergänzung")
        self.assertContains(response, "Lokale Ergänzung speichern")
        self.assertContains(response, "Ausgangsvorlage und ihre archivierten Fassungen bleiben unverändert")
        self.assertContains(response, 'name="expected_version" value="4"')
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        self.assertContains(response, 'for="id_markdown"')
        self.assertContains(response, 'for="id_reason"')
        self.assertNotContains(response, "Frühere Amtszeiten")
        self.assertNotContains(response, "Stammdaten speichern")
        self.assertNotContains(response, f'href="{reverse("registry")}"')
        return response

    def post(self, **data):
        return self.client.post(self.url, {
            "csrfmiddlewaretoken": self.client.cookies[settings.CSRF_COOKIE_NAME].value,
            **data,
        })

    def test_clerk_returns_to_actual_consultation_and_saves_only_local_text(self):
        self.login(self.clerk, self.clerk_context)
        before = self.stored()
        page = self.form_page()
        self.assertContains(page, f'href="{self.detail}"', count=2)
        self.assertContains(page, self.source.subject)
        self.assertContains(page, "2027/41")
        self.assertContains(page, "Fiktives Gremium für Ergänzung")
        self.assertContains(page, "Bisherige lokale Ergänzung")
        self.assertEqual(self.stored(), before)
        response = self.post(markdown="Fiktive neue Ergänzung\nZweite Zeile", reason="Fiktiver Grund", expected_version="4")
        self.assertRedirects(response, reverse("templates"), fetch_redirect_response=False)
        self.consultation.refresh_from_db()
        self.assertEqual(self.consultation.amendment, "Fiktive neue Ergänzung\nZweite Zeile")
        self.assertEqual(self.consultation.version, 5)
        self.assertEqual(self.stored_source(), before[0])
        events = AuditEvent.objects.filter(action="consultation.amended", object_id=str(self.consultation.pk))
        self.assertEqual(events.count(), 1)
        self.assertEqual(events.get().metadata, {"version": 5, "text": self.consultation.amendment, "reason": "Fiktiver Grund"})

    def test_invalid_and_stale_version_keeps_input_and_all_persisted_stands(self):
        self.login(self.clerk, self.clerk_context)
        self.form_page()
        before = self.stored()
        for version in (None, "", "ungueltig", "3"):
            with self.subTest(version=version):
                data = {"markdown": "Mein fiktiver Entwurf", "reason": "Mein Grund"}
                if version is not None:
                    data["expected_version"] = version
                response = self.post(**data)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, "Mein fiktiver Entwurf")
                self.assertContains(response, "Mein Grund")
                if version == "3":
                    self.assertContains(response, "Lokale Ergänzung wurde geändert. Bitte neu laden.")
                    self.assertContains(response, 'name="expected_version" value="3"')
                else:
                    self.assertContains(response, "Fassung der lokalen Ergänzung konnte nicht geprüft werden.")
                    self.assertTrue(response.context["form"]["expected_version"].errors)
                self.assertEqual(self.stored(), before)
        response = self.post(expected_version="4", markdown="", reason="")
        self.assertContains(response, 'class="bm-task-field bm-task-field-error"', count=2)
        self.assertEqual(self.stored(), before)

    def test_chair_return_and_metadata_only_follow_existing_template_read_contract(self):
        self.login(self.chair, self.chair_context)
        before = self.stored()
        response = self.form_page()
        self.assertNotContains(response, self.source.subject)
        self.assertNotContains(response, "Fiktives Gremium für Ergänzung")
        self.assertNotContains(response, "2027/41")
        self.assertNotContains(response, f'href="{self.detail}"')
        self.assertContains(response, "← Zur Vorlagenübersicht")
        self.assertEqual(self.stored(), before)
        # Reuse an ordinary existing template read assignment.
        AccessGrant.objects.create(organization=self.org, membership=self.chair_context,
            resource_kind="template", resource_id=self.source.pk, actions=["read"], reason="Fiktive Leseberechtigung")
        response = self.form_page()
        self.assertContains(response, self.source.subject)
        self.assertContains(response, f'href="{self.detail}"', count=2)
        self.assertEqual(self.stored(), before)
