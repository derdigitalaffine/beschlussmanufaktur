"""Real internal form errors keep the original version and explain recovery."""
import re
from datetime import date

from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils.html import escape

from .models import AuditEvent, Mandate, Membership, Organization, OrganizationRelation, RegistryRecord, User
from .registry import snapshot


@override_settings(SERVER_ROLE="internal")
class HiddenFormFeedbackTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Fiktive Gemeinde", kind="municipality")
        self.other = Organization.objects.create(name="Fiktiver Verband", kind="association")
        self.admin = User.objects.create_user(username="synthetic-version-admin", email="version-admin@example.invalid")
        self.context = Membership.objects.create(
            user=self.admin, organization=self.org, role=Membership.Role.ORGANIZATION_ADMIN,
        )
        Membership.objects.create(user=self.admin, organization=self.other, role=Membership.Role.ORGANIZATION_ADMIN)
        self.client = Client(enforce_csrf_checks=True)
        self.client.force_login(self.admin)
        session = self.client.session
        session["context_id"] = str(self.context.pk)
        session.save()
        self.record = RegistryRecord.objects.create(organization=self.org, kind="room", name="Fiktiver Raum")
        self.committee = RegistryRecord.objects.create(organization=self.org, kind="committee", name="Fiktiver Rat")
        self.term = RegistryRecord.objects.create(
            organization=self.org, kind="term", name="Fiktive Amtszeit",
            starts_on=date(2026, 1, 1), ends_on=date(2027, 12, 31),
        )
        self.function = RegistryRecord.objects.create(organization=self.org, kind="function", name="Fiktives Amt")
        self.mandate = Mandate.objects.create(
            committee=self.committee, term=self.term, function=self.function, user=self.admin,
            starts_on=date(2026, 1, 1), ends_on=date(2027, 12, 31),
        )
        self.relation = OrganizationRelation.objects.create(
            source=self.org, target=self.other, description="Fiktive Beziehung",
        )

    def task_form_markup(self, response):
        markup = re.search(
            r'<form[^>]*class="bm-task-form"[^>]*>(.*?)</form>',
            response.content.decode(response.charset), re.DOTALL,
        )
        self.assertIsNotNone(markup)
        return markup.group(1)

    def token(self, response):
        # The global shell has its own POST; require exactly one token in
        # the edited form, not in the entire page.
        markup = self.task_form_markup(response)
        tokens = re.findall(r'name="csrfmiddlewaretoken" value="([^"]+)"', markup)
        self.assertEqual(len(tokens), 1)
        return tokens[0]

    def form_page(self, url):
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "bm-hidden-field-feedback")
        self.assertContains(response, 'name="expected_version"', count=1)
        return response

    def before(self):
        data = []
        for obj in (self.record, self.mandate, self.org, self.relation):
            obj.refresh_from_db()
            data.append(snapshot(obj))
        return data, AuditEvent.objects.count()

    def post(self, url, data, token):
        return self.client.post(url, data, HTTP_X_CSRFTOKEN=token)

    def assert_version_error(self, response, fields, submitted):
        self.assertEqual(response.status_code, 200)
        form = response.context["form"]
        self.assertEqual(set(form.errors), set(fields))
        self.assertContains(response, "bm-hidden-field-feedback", count=1)
        self.assertContains(response, "Der Formularstand fehlt oder ist ungültig.", count=1)
        self.assertContains(response, "Sichern Sie Ihre eingegebenen Angaben")
        for err in form["expected_version"].errors:
            self.assertContains(response, escape(err), count=1)
        self.assertEqual(form["expected_version"].value(), submitted.get("expected_version"))
        self.assertContains(response, 'name="expected_version"', count=1)
        for key in ("reason", "name", "description"):
            if key in submitted:
                self.assertEqual(form[key].value(), submitted[key])
        self.assertTrue(self.token(response))

    def cases(self):
        return [
            (reverse("registry_edit", args=["record", self.record.pk]), {
                "kind": "room", "name": "Eingegebener neuer Raum", "reason": "Fiktiver Grund",
            }),
            (reverse("registry_edit", args=["mandate", self.mandate.pk]), {
                "committee": str(self.committee.pk), "term": str(self.term.pk),
                "function": str(self.function.pk), "user": str(self.admin.pk),
                "starts_on": "2026-01-02", "ends_on": "2027-12-30", "voting": "on",
                "reason": "Fiktive Amtsänderung",
            }),
            (reverse("structure"), {
                "name": "Eingegebene neue Gemeinde", "kind": "municipality", "advanced_enabled": "on",
                "reason": "Fiktiver Strukturgrund",
            }),
            (reverse("relation_edit", args=[self.relation.pk]), {
                "target": str(self.other.pk), "description": "Eingegebene Beziehung", "reason": "Fiktiver Beziehungsgrund",
            }),
        ]

    def test_missing_version_is_visible_in_each_existing_form_without_mutation(self):
        expected = self.before()
        for url, data in self.cases():
            with self.subTest(url=url):
                initial = self.form_page(url)
                for version in (None, ""):
                    submitted = dict(data)
                    if version is not None:
                        submitted["expected_version"] = version
                    response = self.post(url, submitted, self.token(initial))
                    self.assert_version_error(response, ("expected_version",), submitted)
                    self.assertEqual(self.before(), expected)

    def test_invalid_integer_and_visible_errors_remain_distinct(self):
        before = self.before()
        record_url, data = self.cases()[0]
        initial = self.form_page(record_url)
        invalid = dict(data, expected_version="ungueltig", name="")
        response = self.post(record_url, invalid, self.token(initial))
        self.assert_version_error(response, ("expected_version", "name"), invalid)
        self.assertContains(response, 'id="id_name_error"', count=1)
        visible_only = dict(data, expected_version=initial.context["form"]["expected_version"].value(), name="")
        response = self.post(record_url, visible_only, self.token(initial))
        self.assertEqual(set(response.context["form"].errors), {"name"})
        self.assertNotContains(response, "bm-hidden-field-feedback")
        self.assertContains(response, 'id="id_name_error"', count=1)
        self.assertEqual(self.before(), before)

    def test_stale_valid_token_still_uses_original_nonfield_feedback(self):
        before = self.before()
        url, data = self.cases()[0]
        initial = self.form_page(url)
        submitted = dict(data, expected_version=999)
        response = self.post(url, submitted, self.token(initial))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Zwischenzeitlich geändert. Bitte neu laden.")
        self.assertNotContains(response, "bm-hidden-field-feedback")
        self.assertEqual(response.context["form"]["expected_version"].value(), "999")
        self.assertEqual(self.before(), before)
