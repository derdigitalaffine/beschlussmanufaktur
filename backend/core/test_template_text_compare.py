import hashlib
import json

from django.test import TestCase, override_settings
from django.urls import reverse

from .models import Membership, Organization, PublicRecord, Template, TemplateKind, TemplateVersion, User
from .templates_service import archive


@override_settings(SERVER_ROLE="internal")
class TemplateTextCompareTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Beispiel", kind="association")
        self.user = User.objects.create_user(username="verfasser", email="verfasser@example.test")
        self.context = Membership.objects.create(user=self.user, organization=self.org, role="author")
        self.kind = TemplateKind.objects.create(organization=self.org, name="Beispielvorlage")
        self.client.force_login(self.user)
        session = self.client.session
        session["context_id"] = str(self.context.pk)
        session.save()

    def compare(self, old_internal, new_internal, old_public, new_public, legacy=None):
        obj = Template.objects.create(
            organization=self.org, kind=self.kind, author=self.user, subject="Beispiel",
            reference="AZ-1", markdown=old_internal, public_markdown=old_public,
            version=1,
        )
        if legacy is None:
            older = archive(obj, self.user, "Archivbeispiel")
        else:
            snapshot = {"markdown": old_internal, "subject": obj.subject, "reference": obj.reference}
            if legacy == "null":
                snapshot["public_markdown"] = None
            older = TemplateVersion.objects.create(
                template=obj, version=1, snapshot=snapshot, author=self.user,
                reason="Synthetische Altfassung",
                digest=hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest(),
            )
        obj.markdown, obj.public_markdown, obj.version = new_internal, new_public, 2
        obj.save(update_fields=["markdown", "public_markdown", "version"])
        url = f"/vorlagen/{obj.pk}/version/1/"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'href="{reverse("template_detail", args=[obj.pk])}#template-version-1"')
        self.assertContains(response, older.digest)
        self.assertContains(response, "Betreff und Aktenzeichen sind unverändert.")
        obj.refresh_from_db()
        older.refresh_from_db()
        self.assertEqual(obj.version, 2)
        self.assertEqual(obj.markdown, new_internal)
        self.assertEqual(obj.public_markdown, new_public)
        self.assertEqual(older.snapshot["markdown"], old_internal)
        self.assertFalse(PublicRecord.objects.exists())
        return response

    def public_section(self, response):
        return response.content.decode().split('aria-labelledby="public-text-diff-heading"', 1)[1].split("</section>", 1)[0]

    def test_public_only_difference_does_not_change_internal_comparison(self):
        response = self.compare("Interne Notiz", "Interne Notiz",
                                "--- Alter Entwurf", "+++ Neuer Entwurf\n<Anlage>")
        self.assertContains(response, "Keine Unterschiede in den Textzeilen der Vorlage.")
        comparison = response.context["public_text"]
        self.assertEqual((comparison["added"], comparison["removed"]), (2, 1))
        self.assertEqual(response.context["internal_text"]["diff"], "")
        section = self.public_section(response)
        self.assertIn("Hinzugefügte Zeilen: 2 · Entfernte Zeilen: 1", section)
        self.assertIn("&lt;Anlage&gt;", section)
        self.assertNotIn("<Anlage>", section)
        self.assertNotIn("Interne Notiz", section)
        self.assertIn("Das zeigt keinen tatsächlichen Veröffentlichungsstand an.", section)

    def test_internal_only_difference_does_not_enter_public_comparison(self):
        response = self.compare("Alt intern", "Neu intern", "Gleicher öffentlicher Text",
                                "Gleicher öffentlicher Text")
        self.assertEqual(response.context["internal_text"]["added"], 1)
        self.assertEqual(response.context["internal_text"]["removed"], 1)
        self.assertTrue(response.context["public_text"]["identical"])
        section = self.public_section(response)
        self.assertIn("Die gesonderten öffentlichen Texte sind unverändert.", section)
        self.assertNotIn("Neu intern", section)

    def test_missing_empty_added_removed_or_line_ending_only_variants(self):
        cases = (
            ("", "", None, "Beide gespeicherten Textfelder sind leer.", (0, 0)),
            ("", "Neu", None, "Hinzugefügte Zeilen: 1 · Entfernte Zeilen: 0", (1, 0)),
            ("Alt", "", None, "Hinzugefügte Zeilen: 0 · Entfernte Zeilen: 1", (0, 1)),
            ("Zeile\n", "Zeile", None, "unterscheiden sich bei Zeilenumbrüchen oder Zeilenenden", (0, 0)),
            ("", "Neu", "missing", "kein öffentlicher Textwert erfasst", None),
            ("", "", "null", "kein öffentlicher Textwert erfasst", None),
        )
        for before, after, legacy, phrase, counts in cases:
            with self.subTest(before=before, after=after, legacy=legacy):
                response = self.compare("Intern", "Intern", before, after, legacy)
                section = self.public_section(response)
                self.assertIn(phrase, section)
                diff = response.context["public_text"]
                self.assertEqual(diff["available"], counts is not None)
                if counts is not None:
                    self.assertEqual((diff["added"], diff["removed"]), counts)
                else:
                    self.assertEqual(diff["diff"], "")
