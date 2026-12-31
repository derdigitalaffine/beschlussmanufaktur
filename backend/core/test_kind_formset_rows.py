import re
from copy import deepcopy

from django.test import Client, TestCase, override_settings
from django.urls import reverse

from .models import Membership, Organization, TemplateKind, User


@override_settings(SERVER_ROLE="internal")
class KindFormsetRowsTests(TestCase):
    def setUp(self):
        org = Organization.objects.create(name="Fiktive Gemeinde", kind="association", advanced_enabled=True)
        self.admin = User.objects.create_user(username="fields-admin", email="fields-admin@example.invalid",
                                             advanced_mode=True)
        member = Membership.objects.create(user=self.admin, organization=org, role="organization_admin")
        self.kind = TemplateKind.objects.create(
            organization=org, name="Fiktive Vorlagenart", initial_markdown="## Eigener Text",
            four_eyes=True,
            fields=[
                {"key": "keep", "label": "Bestehendes Feld", "type": "text", "required": True},
                {"key": "obsolete", "label": "Altes Feld", "type": "text", "required": False},
            ],
            workflow=[
                {"name": "Bestehende Prüfung", "role": "reviewer", "group": 1},
                {"name": "Alte Prüfung", "role": "clerk", "group": 2},
            ],
        )
        self.client = Client(enforce_csrf_checks=True)
        self.client.force_login(self.admin)
        session = self.client.session
        session["context_id"] = str(member.pk)
        session.save()
        self.url = reverse("kind_edit", args=[self.kind.pk])

    def initial(self):
        response = self.client.get(self.url, {"felder": 2, "schritte": 2})
        self.assertEqual(response.status_code, 200)
        return response

    def csrf(self, response):
        match = re.search(rb'name="csrfmiddlewaretoken" value="([^"]+)"', response.content)
        self.assertIsNotNone(match)
        return match.group(1).decode("ascii")

    def added_form_data(self, response):
        # The indices and management values match what adding precisely one
        # empty form in each browser formset submits, without replacing existing rows.
        return {
            "csrfmiddlewaretoken": self.csrf(response), "expected": response.context["form"]["expected"].value(),
            "name": self.kind.name, "initial_markdown": "## Weiterbearbeiteter Text", "four_eyes": "on",
            "fields-TOTAL_FORMS": "3", "fields-INITIAL_FORMS": "2",
            "fields-MIN_NUM_FORMS": "0", "fields-MAX_NUM_FORMS": "40",
            "steps-TOTAL_FORMS": "3", "steps-INITIAL_FORMS": "2",
            "steps-MIN_NUM_FORMS": "0", "steps-MAX_NUM_FORMS": "12",
            "fields-0-key": "keep", "fields-0-label": "Bearbeitetes Feld",
            "fields-0-type": "text", "fields-0-required": "on",
            "fields-1-key": "obsolete", "fields-1-label": "Altes Feld", "fields-1-type": "text",
            "fields-1-DELETE": "on",
            "fields-2-key": "additional", "fields-2-label": "Neues Feld", "fields-2-type": "boolean",
            "steps-0-name": "Bearbeitete Prüfung", "steps-0-role": "reviewer", "steps-0-group": "1",
            "steps-1-name": "Alte Prüfung", "steps-1-role": "clerk", "steps-1-group": "2",
            "steps-1-DELETE": "on",
            "steps-2-name": "Neuer Schritt", "steps-2-role": "clerk", "steps-2-group": "2",
            "steps-2-condition_field": "additional", "steps-2-condition_value": "true",
        }

    def assert_templates(self, response):
        self.assertContains(response, 'data-formset-prefix="fields"')
        self.assertContains(response, 'data-formset-prefix="steps"')
        self.assertContains(response, 'data-formset-empty', count=2)
        self.assertContains(response, 'name="fields-__prefix__-key"')
        self.assertContains(response, 'for="id_fields-__prefix__-key"')
        self.assertContains(response, 'name="steps-__prefix__-name"')
        self.assertContains(response, 'for="id_steps-__prefix__-name"')
        self.assertContains(response, 'name="fields-__prefix__-DELETE"')
        self.assertContains(response, 'name="steps-__prefix__-DELETE"')
        self.assertContains(response, 'aria-describedby="kind-fields-row-status" hidden')
        self.assertContains(response, 'aria-describedby="kind-steps-row-status" hidden')
        self.assertContains(response, 'formset_rows.js')
        self.assertContains(response, 'ux-formset-rows.css')
        self.assertContains(response, 'Zeilen neu laden')
        self.assertContains(response, 'Ungespeicherte Eingaben zuvor sichern.')

    def test_actual_advanced_get_supplies_inert_templates_and_simple_mode_does_not(self):
        response = self.initial()
        self.assert_templates(response)
        for key, maximum in (("fieldset", 40), ("stepset", 12)):
            forms = response.context[key]
            self.assertEqual(forms.total_form_count(), 2)
            self.assertEqual(forms.initial_form_count(), 2)
            self.assertEqual(forms.max_num, maximum)
        self.admin.advanced_mode = False
        self.admin.save(update_fields=["advanced_mode"])
        simple = self.client.get(self.url)
        self.assertEqual(simple.status_code, 200)
        self.assertNotContains(simple, 'data-formset-empty')
        self.assertNotContains(simple, 'formset_rows.js')
        self.assertNotContains(simple, 'name="fields-TOTAL_FORMS"')

    def test_actual_formset_post_preserves_edit_and_delete_with_new_indices(self):
        response = self.initial()
        saved = self.client.post(self.url, self.added_form_data(response))
        self.assertEqual(saved.status_code, 302)
        self.kind.refresh_from_db()
        self.assertEqual(self.kind.initial_markdown, "## Weiterbearbeiteter Text")
        self.assertEqual(self.kind.fields, [
            {"key": "keep", "label": "Bearbeitetes Feld", "type": "text", "required": True},
            {"key": "additional", "label": "Neues Feld", "type": "boolean", "required": False},
        ])
        self.assertEqual(self.kind.workflow, [
            {"name": "Bearbeitete Prüfung", "role": "reviewer", "group": 1},
            {"name": "Neuer Schritt", "role": "clerk", "group": 2,
             "condition": {"field": "additional", "equals": True}},
        ])

    def test_actual_invalid_post_retains_added_rows_delete_and_validation(self):
        original = deepcopy((self.kind.fields, self.kind.workflow, self.kind.initial_markdown))
        response = self.initial()
        data = self.added_form_data(response)
        data["fields-2-label"] = ""
        rejected = self.client.post(self.url, data)
        self.assertEqual(rejected.status_code, 200)
        self.assert_templates(rejected)
        fields, steps = rejected.context["fieldset"], rejected.context["stepset"]
        self.assertEqual(fields.total_form_count(), 3)
        self.assertEqual(steps.total_form_count(), 3)
        self.assertEqual(fields.initial_form_count(), 2)
        self.assertEqual(fields.forms[0]["label"].value(), "Bearbeitetes Feld")
        self.assertTrue(fields.forms[1]["DELETE"].value())
        self.assertEqual(fields.forms[2]["key"].value(), "additional")
        self.assertIn("label", fields.forms[2].errors)
        self.assertTrue(steps.forms[1]["DELETE"].value())
        self.assertEqual(steps.forms[2]["name"].value(), "Neuer Schritt")
        self.assertContains(rejected, 'id="id_fields-2-label"')
        self.assertContains(rejected, 'aria-invalid="true"')
        self.kind.refresh_from_db()
        self.assertEqual((self.kind.fields, self.kind.workflow, self.kind.initial_markdown), original)

    def test_server_maximum_still_rejects_excess_management_count(self):
        original = deepcopy((self.kind.fields, self.kind.workflow, self.kind.initial_markdown))
        for prefix, total, key, maximum in (("fields", 41, "fieldset", 40), ("steps", 13, "stepset", 12)):
            with self.subTest(prefix=prefix):
                data = self.added_form_data(self.initial())
                data[prefix + "-TOTAL_FORMS"] = str(total)
                rejected = self.client.post(self.url, data)
                self.assertEqual(rejected.status_code, 200)
                formset = rejected.context[key]
                self.assertTrue(formset.non_form_errors())
                self.assertEqual(formset.total_form_count(), maximum)
                self.kind.refresh_from_db()
                self.assertEqual((self.kind.fields, self.kind.workflow, self.kind.initial_markdown), original)
