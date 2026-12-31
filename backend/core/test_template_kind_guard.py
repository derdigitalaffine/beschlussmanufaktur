import re

from django.test import Client, TestCase, override_settings
from django.urls import reverse

from .models import Membership, Organization, Template, TemplateKind, TemplateVersion, User


@override_settings(SERVER_ROLE="internal")
class TemplateKindGuardTests(TestCase):
    def setUp(self):
        org = Organization.objects.create(name="Musterverwaltung", kind="association")
        user = User.objects.create_user(username="kind-guard", email="guard@example.org")
        membership = Membership.objects.create(user=user, organization=org, role="author")
        self.kind = TemplateKind.objects.create(
            organization=org, name="Andere Fachvorlage", initial_markdown="Neue Vorgabe",
        )
        self.client = Client(enforce_csrf_checks=True)
        self.client.force_login(user)
        session = self.client.session
        session["context_id"] = str(membership.pk)
        session.save()
        self.url = reverse("template_new")

    def assert_guard(self, response):
        self.assertContains(response, 'Ungespeicherte Eingaben gehen beim Wechsel verloren.')
        self.assertContains(response, '<input type="checkbox" id="template-kind-confirm" required aria-describedby="template-kind-warning">', html=True)
        self.assertContains(response, '<label class="template-kind-confirmation" for="template-kind-confirm">', html=False)
        self.assertContains(response, 'Vorlagenart wechseln und Eingaben verwerfen')
        self.assertContains(response, '<form method="get" action="/vorlagen/neu/" class="template-kind-form">', html=False)
        self.assertContains(response, '<form method="post" class="template-editor-form">', html=False)

    def csrf_token(self, response):
        match = re.search(rb\'name="csrfmiddlewaretoken" value="([^"]+)"\', response.content)
        self.assertIsNotNone(match)
        return match.group(1).decode("ascii")

    def test_new_and_invalid_post_warn_without_saving_or_losing_failed_post(self):
        first = self.client.get(self.url)
        self.assert_guard(first)
        self.assertEqual(Template.objects.count(), 0)
        data = {
            "subject": "", "classification": "internal", "reference": "REF-TEST",
            "markdown": "Eigener interner Entwurf", "public_markdown": "Eigener öffentlicher Entwurf",
            "reason": "Eigener Änderungsgrund", "expected_version": 1,
            "kind": str(self.kind.pk), "csrfmiddlewaretoken": self.csrf_token(first),
        }
        rejected = self.client.post(self.url, data)
        self.assert_guard(rejected)
        for key in ("reference", "markdown", "public_markdown", "reason"):
            self.assertEqual(rejected.context["form"][key].value(), data[key])
        self.assertEqual(Template.objects.count(), 0)
        self.assertEqual(TemplateVersion.objects.count(), 0)
        selected = self.client.get(self.url, {"kind": str(self.kind.pk)})
        self.assert_guard(selected)
        self.assertEqual(selected.context["form"]["markdown"].value(), "Neue Vorgabe")
        self.assertEqual(selected.context["selection"], str(self.kind.pk))
        self.assertEqual(Template.objects.count(), 0)
        self.assertEqual(TemplateVersion.objects.count(), 0)

    def test_normal_save_has_no_kind_confirm_requirement_and_edit_has_no_switch(self):
        first = self.client.get(self.url, {"kind": str(self.kind.pk)})
        data = {
            "subject": "Normale Fachvorlage", "classification": "internal",
            "markdown": "Gespeicherter Testtext", "public_markdown": "Gesonderter Text",
            "reason": "Testentwurf", "expected_version": 1, "kind": str(self.kind.pk),
            "csrfmiddlewaretoken": self.csrf_token(first),
        }
        result = self.client.post(self.url, data)
        self.assertEqual(result.status_code, 302)
        item = Template.objects.get()
        self.assertEqual(item.kind_id, self.kind.pk)
        self.assertEqual(item.markdown, data["markdown"])
        self.assertEqual(item.public_markdown, data["public_markdown"])
        self.assertEqual(item.versions.count(), 1)
        edit = self.client.get(reverse("template_edit", args=[item.pk]))
        self.assertEqual(edit.status_code, 200)
        self.assertNotContains(edit, 'id="template-kind-confirm"')
        self.assertNotContains(edit, 'Vorlagenart wechseln und Eingaben verwerfen')
        self.assertContains(edit, 'Neue Fassung speichern')
