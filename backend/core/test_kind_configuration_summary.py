from django.test import TestCase, override_settings
from django.urls import reverse

from .configuration_editor import fingerprint
from .models import Membership, Organization, TemplateKind, User


@override_settings(SERVER_ROLE="internal")
class KindConfigurationSummaryTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Beispiel", kind="association", advanced_enabled=False)
        self.admin = User.objects.create_user(username="verwaltung", email="verwaltung@example.test",
                                             advanced_mode=False)
        self.context = Membership.objects.create(user=self.admin, organization=self.org,
                                                  role="organization_admin")
        self.client.force_login(self.admin)
        session = self.client.session
        session["context_id"] = str(self.context.pk)
        session.save()
        self.standard = TemplateKind.objects.create(organization=self.org, name="Standardart")
        self.custom = TemplateKind.objects.create(
            organization=self.org, name="Eigene Art", initial_markdown="## Vorlage", four_eyes=True,
            fields=[
                {"key": "bedarf", "label": "Besonderer Bedarf", "type": "boolean", "required": True},
                {"key": "hinweis", "label": "Hinweis", "type": "text", "required": False},
            ],
            workflow=[
                {"name": "Fachprüfung A", "role": "reviewer", "group": 1},
                {"name": "Fachprüfung B", "role": "reviewer", "group": 1,
                 "condition": {"field": "bedarf", "equals": True}},
                {"name": "Interne Bereitstellung", "role": "clerk"},
            ],
        )
        other = Organization.objects.create(name="Andere Gemeinde", kind="association")
        TemplateKind.objects.create(organization=other, name="Nicht in dieser Liste")

    def assert_custom_summary(self, response):
        self.assertContains(response, "<dt>Zusatzfelder</dt><dd>2</dd>", count=1, html=True)
        self.assertContains(response, "Eigener Prüfweg · 3 konfigurierte Schritte", count=1)
        self.assertContains(response, "Besonderer Bedarf · Pflichtfeld", count=1)
        self.assertContains(response, "Hinweis · Optional", count=1)
        self.assertContains(response, "Fachprüfung A · Gruppe 1", count=1)
        self.assertContains(response, "Fachprüfung B · Gruppe 1 · Bedingt durch Zusatzfeld bedarf", count=1)
        self.assertContains(response, "Interne Bereitstellung · Gruppe 3", count=1)
        self.assertContains(response, "Bedingte Schritte werden nur bei erfüllter Bedingung ausgeführt.", count=1)

    def test_list_has_one_open_target_and_two_truthful_configuration_modes(self):
        response = self.client.get(reverse("kind_list"))
        self.assertContains(response, "<dt>Zusatzfelder</dt><dd>0</dd>", count=1, html=True)
        self.assertContains(response, "<dd>Standardprüfweg</dd>", count=1, html=True)
        self.assert_custom_summary(response)
        self.assertContains(response, "Vieraugenprinzip aktiv", count=1)
        self.assertNotContains(response, "Nicht in dieser Liste")
        for kind in (self.standard, self.custom):
            self.assertContains(response, f'href="{reverse("kind_edit", args=[kind.pk])}"', count=1)

    def test_simple_mode_exposes_preserved_configuration_without_edit_fields(self):
        url = reverse("kind_edit", args=[self.custom.pk])
        response = self.client.get(url)
        self.assertContains(response, "Im einfachen Modus erhaltene Einstellungen")
        self.assert_custom_summary(response)
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        self.assertContains(response, 'name="expected"')
        self.assertNotContains(response, 'name="fields-TOTAL_FORMS"')
        self.assertNotContains(response, 'name="steps-TOTAL_FORMS"')
        old_fields, old_workflow = self.custom.fields, self.custom.workflow
        saved = self.client.post(url, {
            "name": "Eigene Art umbenannt", "initial_markdown": self.custom.initial_markdown,
            "four_eyes": "on", "expected": fingerprint(self.custom),
        })
        self.assertEqual(saved.status_code, 302)
        self.custom.refresh_from_db()
        self.assertEqual(self.custom.name, "Eigene Art umbenannt")
        self.assertEqual(self.custom.fields, old_fields)
        self.assertEqual(self.custom.workflow, old_workflow)
        self.assertTrue(self.custom.four_eyes)
        self.assert_custom_summary(self.client.get(url))

    def test_advanced_mode_keeps_existing_management_forms(self):
        self.org.advanced_enabled = True
        self.org.save(update_fields=["advanced_enabled"])
        self.admin.advanced_mode = True
        self.admin.save(update_fields=["advanced_mode"])
        response = self.client.get(reverse("kind_edit", args=[self.custom.pk]))
        self.assertContains(response, 'name="fields-TOTAL_FORMS"')
        self.assertContains(response, 'name="steps-TOTAL_FORMS"')
        self.assertNotContains(response, "Im einfachen Modus erhaltene Einstellungen")
