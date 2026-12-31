from unittest.mock import patch

from django.test import TestCase, override_settings
from django.urls import reverse

from . import sample_data
from .models import AuditEvent, Membership, Organization, RegistryRecord, SampleBundle, User


@override_settings(SERVER_ROLE="internal")
class SampleDataPreviewTests(TestCase):
    def setUp(self):
        self.parent = Organization.objects.create(name="Beispiel", kind="association")
        self.author = User.objects.create_user(username="anleger", email="anleger@example.test")
        self.author_context = Membership.objects.create(
            user=self.author, organization=self.parent, role="organization_admin",
        )
        self.admin = User.objects.create_user(username="verwaltung", email="verwaltung@example.test")
        self.context = Membership.objects.create(
            user=self.admin, organization=self.parent, role="organization_admin",
        )
        self.bundle = sample_data.create(self.author, self.author_context)
        self.client.force_login(self.admin)
        session = self.client.session
        session["context_id"] = str(self.context.pk)
        session.save()
        self.url = reverse("sample_data")

    def snapshot(self):
        return {
            "organizations": list(Organization.objects.order_by("pk").values()),
            "records": list(RegistryRecord.objects.order_by("pk").values()),
            "memberships": list(Membership.objects.order_by("pk").values()),
            "bundles": list(SampleBundle.objects.order_by("pk").values()),
            "audit": list(AuditEvent.objects.order_by("pk").values()),
        }

    def preview(self):
        before = self.snapshot()
        response = self.client.get(self.url, {"check": self.bundle.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.snapshot(), before)
        return response

    def test_explicit_preview_uses_existing_checks_without_writing(self):
        before = self.snapshot()
        with patch("core.sample_data.check", wraps=sample_data.check) as checked:
            response = self.client.get(self.url)
            checked.assert_not_called()
            self.assertContains(response, f'href="{self.url}?check={self.bundle.pk}#sample-preview-{self.bundle.pk}"',
                                count=1)
            self.assertContains(response, "Verwaltungsrolle für die erzeugende Person")
            self.assertNotContains(response, "Ihre ausdrückliche Verwaltungsrolle")
            self.assertContains(response, "Testpaket entfernen")
            self.assertEqual(self.snapshot(), before)
            result = self.preview()
            checked.assert_called_once()
            self.assertEqual(checked.call_args.args[0].pk, self.bundle.pk)
        self.assertTrue(result.context["preview"]["ok"])
        self.assertContains(result, "Vorprüfung: keine Sperre festgestellt.")
        self.assertContains(result, "Beim tatsächlichen Löschen werden alle Voraussetzungen erneut serverseitig geprüft.")
        self.assertContains(result, f'id="sample-preview-{self.bundle.pk}" tabindex="-1" role="status"')
        self.assertContains(result, 'name="csrfmiddlewaretoken"')
        self.assertContains(result, 'name="action" value="remove"')
        self.assertContains(result, f'name="bundle" value="{self.bundle.pk}"')

    def test_changed_records_and_missing_mark_are_reported_without_removal(self):
        extra = RegistryRecord.objects.create(
            organization=self.bundle.organization, kind="room", name="Synthetische Ergänzung",
        )
        result = self.preview()
        self.assertFalse(result.context["preview"]["ok"])
        self.assertContains(result, "Vorprüfung: Entfernung gesperrt.")
        self.assertContains(result, "Beispieldaten wurden verändert oder ergänzt.")
        self.assertNotContains(result, 'name="action" value="remove"')
        self.assertTrue(RegistryRecord.objects.filter(pk=extra.pk).exists())
        Organization.objects.filter(pk=self.bundle.organization_id).update(is_test_data=False)
        result = self.preview()
        self.assertFalse(result.context["preview"]["ok"])
        self.assertContains(result, "Testdatenmarkierung fehlt")
        self.assertContains(result, "Körperschaft ist nicht mehr als Testdaten markiert.")
        self.assertNotContains(result, 'name="action" value="remove"')

    def test_invalid_selection_does_not_run_preconditions_or_write(self):
        before = self.snapshot()
        with patch("core.sample_data.check", wraps=sample_data.check) as checked:
            response = self.client.get(self.url, {"check": "nicht-vorhanden"})
        checked.assert_not_called()
        self.assertIsNone(response.context["preview"])
        self.assertContains(response, "Für diese Auswahl ist kein Testpaket vorhanden.")
        self.assertEqual(self.snapshot(), before)
