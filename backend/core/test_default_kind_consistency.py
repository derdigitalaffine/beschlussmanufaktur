from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse

from .models import Membership, Organization, Template, TemplateKind, TemplateVersion, User
from .template_views import TemplateForm


class DefaultKindConsistencyTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Fiktive Gemeinde", kind="municipality")
        self.user = User.objects.create_user(username="kind-fixture", email="kind-fixture@example.invalid")
        self.context = Membership.objects.create(organization=self.org, user=self.user, role="author")
        self.client.force_login(self.user)
        session = self.client.session
        session["context_id"] = str(self.context.pk)
        session.save()
        self.url = reverse("template_new")
        self.field = {"key": "fachtext", "label": "Fiktiver Pflichtnachweis", "type": "text", "required": True}

    def configured(self, organization=None):
        return TemplateKind.objects.create(
            organization=organization or self.org, name="Beschlussvorlage",
            fields=[self.field], initial_markdown="## Eigener Vorlagentext",
            workflow=[{"name": "Fachprüfung", "role": "reviewer", "group": 1}],
            four_eyes=True,
        )

    def data(self, kind="default:Beschlussvorlage", **extra):
        return {
            "subject": "Fiktiver Betreff",
            "reference": "T-1", "classification": "internal",
            "markdown": "Fiktiver Entwurf, der erhalten bleiben muss.",
            "public_markdown": "Gesonderter Entwurf",
            "expected_version": 1, "reason": "Fiktive Anlage",
            "kind": kind, **extra,
        }

    def assert_no_template(self):
        self.assertFalse(Template.objects.exists())
        self.assertFalse(TemplateVersion.objects.exists())

    def test_default_and_explicit_kind_resolve_same_configured_required_fields(self):
        kind = self.configured()
        for params in ({}, {"kind": "default:Beschlussvorlage"}, {"kind": str(kind.pk)}):
            with self.subTest(params=params):
                response = self.client.get(self.url, params)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.context["kind"].pk, kind.pk)
                self.assertEqual(response.context["selection"], str(kind.pk))
                self.assertEqual(response.context["form"]["markdown"].value(), kind.initial_markdown)
                self.assertTrue(response.context["form"].fields["extra_fachtext"].required)
                self.assertContains(response, "Fiktiver Pflichtnachweis")
                self.assertContains(response, f'value="{kind.pk}" selected')
                self.assertNotContains(response, '<option value="default:Beschlussvorlage"')
        self.assert_no_template()
        self.assertEqual(TemplateKind.objects.count(), 1)

        rejected = self.client.post(self.url, self.data())
        self.assertContains(rejected, "Fiktiver Pflichtnachweis")
        self.assertContains(rejected, "Fiktiver Entwurf, der erhalten bleiben muss.")
        self.assertIn("extra_fachtext", rejected.context["form"].errors)
        self.assert_no_template()
        result = self.client.post(self.url, self.data(extra_fachtext="Vollständiger Nachweis"))
        self.assertEqual(result.status_code, 302)
        obj = Template.objects.get()
        self.assertEqual(obj.kind_id, kind.pk)
        self.assertEqual(obj.fields, {"fachtext": "Vollständiger Nachweis"})
        self.assertEqual(obj.versions.get(version=1).snapshot["fields"], obj.fields)
        kind.refresh_from_db()
        self.assertTrue(kind.four_eyes)
        self.assertEqual(kind.workflow[0]["name"], "Fachprüfung")

    def test_unconfigured_default_and_other_organization_remain_separate(self):
        other = Organization.objects.create(name="Andere Fiktivgemeinde", kind="municipality")
        foreign = self.configured(other)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["selection"], "default:Beschlussvorlage")
        self.assertNotIn("extra_fachtext", response.context["form"].fields)
        self.assertEqual(TemplateKind.objects.count(), 1)
        self.assert_no_template()
        saved = self.client.post(self.url, self.data())
        self.assertEqual(saved.status_code, 302)
        obj = Template.objects.get()
        self.assertEqual(obj.kind.organization_id, self.org.pk)
        self.assertNotEqual(obj.kind_id, foreign.pk)
        self.assertEqual(obj.fields, {})

    def test_new_configured_kind_appearing_after_validation_requires_review(self):
        original = TemplateForm.is_valid
        created = []

        def validate_then_configure(form):
            result = original(form)
            if result and form.kind._state.adding and not created:
                created.append(self.configured())
            return result

        # A controlled interleave at the existing validation/transaction
        # boundary. No real concurrent process or production configuration.
        with patch.object(TemplateForm, "is_valid", validate_then_configure):
            response = self.client.post(self.url, self.data())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["kind"].pk, created[0].pk)
        self.assertContains(response, "Die Vorlagenart wurde zwischenzeitlich geändert.")
        self.assertContains(response, "Fiktiver Entwurf, der erhalten bleiben muss.")
        self.assertIn("extra_fachtext", response.context["form"].errors)
        self.assert_no_template()
        self.assertEqual(TemplateKind.objects.count(), 1)
        confirmed = self.client.post(self.url, self.data(kind=str(created[0].pk), extra_fachtext="Neu geprüft"))
        self.assertEqual(confirmed.status_code, 302)
        self.assertEqual(Template.objects.get().fields, {"fachtext": "Neu geprüft"})

    def test_existing_kind_change_after_validation_requires_review(self):
        kind = self.configured()
        new_field = {"key": "neu", "label": "Neuer Pflichtnachweis", "type": "text", "required": True}
        original = TemplateForm.is_valid
        changed = []

        def validate_then_update(form):
            result = original(form)
            if result and not changed:
                TemplateKind.objects.filter(pk=kind.pk).update(fields=[self.field, new_field])
                changed.append(True)
            return result

        with patch.object(TemplateForm, "is_valid", validate_then_update):
            response = self.client.post(self.url, self.data(kind=str(kind.pk), extra_fachtext="Vorhanden"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Die Vorlagenart wurde zwischenzeitlich geändert.")
        self.assertEqual(response.context["form"]["extra_fachtext"].value(), "Vorhanden")
        self.assertIn("extra_neu", response.context["form"].errors)
        self.assert_no_template()
        confirmed = self.client.post(self.url, self.data(kind=str(kind.pk), extra_fachtext="Vorhanden", extra_neu="Neu geprüft"))
        self.assertEqual(confirmed.status_code, 302)
        self.assertEqual(Template.objects.get().fields, {"fachtext": "Vorhanden", "neu": "Neu geprüft"})
