from django.test import TestCase, override_settings
from django.urls import reverse

from .models import Template, TemplateKind, TemplateVersion
from .templates_service import archive
from .test_meetings import MeetingFixture


@override_settings(SERVER_ROLE="internal")
class TemplateVersionCompareUITests(MeetingFixture, TestCase):
    def setUp(self):
        super().setUp()
        kind = TemplateKind.objects.create(organization=self.org, name="Testvorlage")
        self.obj = Template.objects.create(
            organization=self.org, kind=kind, author=self.clerk,
            subject="Alter Betreff", reference="", markdown="Text bleibt.",
        )
        self.old = archive(self.obj, self.clerk, "Erstfassung")
        self.obj.version = 2
        self.obj.subject = "Neuer Betreff <Entwurf>"
        self.obj.reference = "AZ-123"
        self.obj.save()
        self.url = reverse("template_compare", args=[self.obj.pk, self.old.version])

    def test_metadata_change_is_visible_even_without_a_text_change(self):
        page = self.client.get(self.url)
        self.assertContains(page, "Keine Unterschiede in den Textzeilen der Vorlage.")
        self.assertContains(page, "Alter Betreff")
        self.assertContains(page, "Neuer Betreff &lt;Entwurf&gt;")
        self.assertContains(page, "AZ-123")
        self.assertContains(page, "Nicht angegeben")
        self.assertContains(page, self.old.digest)
        self.assertNotContains(page, 'class="bm-document-diff"')

    def test_differing_text_and_missing_old_values_are_distinguished(self):
        self.obj.markdown = "Neue Zeile."
        self.obj.save(update_fields=["markdown"])
        delta = self.client.get(self.url)
        self.assertContains(delta, "-Text bleibt.")
        self.assertContains(delta, "+Neue Zeile.")

        TemplateVersion.objects.filter(pk=self.old.pk).update(snapshot={"subject": "Alte Vorlage"})
        missing = self.client.get(self.url)
        self.assertContains(missing, "Ein Textvergleich ist nicht möglich.")
        self.assertContains(missing, "Im Archiv nicht erfasst: Aktenzeichen.")
        self.assertNotContains(missing, "Betreff und Aktenzeichen sind unverändert.")

    def test_return_link_targets_the_exact_archived_version(self):
        self.obj.version = 3
        self.obj.save(update_fields=["version"])
        other = archive(self.obj, self.clerk, "Weitere Archivfassung")
        detail_url = reverse("template_detail", args=[self.obj.pk])
        compared = self.client.get(self.url)
        other_compared = self.client.get(reverse("template_compare", args=[self.obj.pk, other.version]))
        self.assertContains(compared, f'href="{detail_url}#template-version-{self.old.version}"')
        self.assertContains(other_compared, f'href="{detail_url}#template-version-{other.version}"')
        detail = self.client.get(detail_url)
        self.assertContains(detail, f'id="template-version-{self.old.version}" href="{self.url}"', count=1)
        self.assertContains(detail, f'id="template-version-{other.version}"', count=1)

    def test_existing_read_boundary_is_unchanged(self):
        self.client.force_login(self.member)
        session = self.client.session
        session["context_id"] = str(self.m.pk)
        session.save()
        page = self.client.get(self.url)
        self.assertEqual(page.status_code, 403)
        self.assertNotContains(page, self.old.digest, status_code=403)
