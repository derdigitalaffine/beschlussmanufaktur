"""Native in-page reading orientation for the existing protected detail view."""
import re
from uuid import uuid4

from django.test import TestCase, override_settings
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import escape

from config.urls import urlpatterns as base_urlpatterns
from . import replica_views
from .models import ExchangeState, ExternalDocument, Membership, Organization, User


# Exercise the real protected views in the isolated database test process.
# The separate protected/role process continues to test the real URLConf.
urlpatterns = [
    path("vorlagen/", replica_views.documents, name="replica_documents"),
    path("dokumente/<uuid:document_id>/", replica_views.document, name="replica_document"),
    path("dokumente/<uuid:document_id>/anlagen/<uuid:asset_id>/", replica_views.asset, name="replica_asset"),
    path("dokumente/<uuid:document_id>/export/<str:format>/", replica_views.document_export, name="replica_export"),
    path("dokumente/<uuid:document_id>/vorschlag/", replica_views.propose_document, name="replica_propose"),
    *base_urlpatterns,
]


@override_settings(ROOT_URLCONF=__name__, SERVER_ROLE="protected")
class ReplicaDocumentOrientationTests(TestCase):
    def setUp(self):
        org = Organization.objects.create(name="Fiktive Gemeinde", kind="municipality")
        user = User.objects.create_user(username="synthetic-detail-reader", email="detail-reader@example.invalid")
        self.context = Membership.objects.create(organization=org, user=user, role="member")
        ExchangeState.objects.create(channel="protected", revision=1, received_at=timezone.now())
        self.client.force_login(user)
        session = self.client.session
        session["context_id"] = str(self.context.pk)
        session.save()

    def document(self, count, edit=False, number="2026/41"):
        files = [
            {"id": str(uuid4()), "name": "Fiktive Anlage " + str(i + 1) + " & Unterlage.pdf"}
            for i in range(count)
        ]
        return ExternalDocument.objects.create(
            id=uuid4(), organization_id=self.context.organization_id,
            title="Fiktive umfangreiche Vorlage", number=number, version=7,
            markdown="\n\n".join(f"Fiktiver Absatz {i:03d}." for i in range(120)),
            permissions={str(self.context.pk): ["read", "edit"] if edit else ["read"]},
            attachments=files,
        )

    def assert_detail_navigation(self, obj, edit=False):
        response = self.client.get(reverse("replica_document", args=[obj.pk]))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode(response.charset)
        nav = re.search(r'<nav class="bm-document-jump"[^>]*>(.*?)</nav>', html, re.DOTALL)
        self.assertIsNotNone(nav)
        targets = ["document-body-title", "document-files-title"]
        if edit:
            targets.append("document-change-title")
        self.assertEqual(re.findall(r'href="#([^"]+)"', nav.group(1)), targets)
        for target in targets:
            self.assertContains(response, f'id="{target}" tabindex="-1"', count=1)
        self.assertLess(nav.end(), html.index("Fiktiver Absatz 000."))
        self.assertLess(html.index("Fiktiver Absatz 119."), html.index('id="document-files-title"'))
        self.assertContains(response, 'class="bm-document-return" href="#document-body-title"', count=1)
        self.assertContains(response, 'aria-label="Abschnitte dieser Vorlage"')
        self.assertContains(response, "ux-replica-document-detail.css")
        self.assertContains(response, f"Anlagen ({len(obj.attachments)})")
        for fmt in ("pdf", "docx"):
            self.assertContains(response, f'href="{reverse("replica_export", args=[obj.pk, fmt])}"', count=1)
        offsets = []
        for attachment in obj.attachments:
            url = reverse("replica_asset", args=[obj.pk, attachment["id"]])
            self.assertContains(response, f'href="{url}"', count=1)
            self.assertContains(response, f'>{escape(attachment["name"])}</a>', count=1)
            offsets.append(html.index(f'href="{url}"'))
        self.assertEqual(offsets, sorted(offsets))
        proposal = reverse("replica_propose", args=[obj.pk])
        if edit:
            self.assertContains(response, f'href="{proposal}"', count=1)
            self.assertContains(response, "Ihr Vorschlag wird intern getrennt geprüft")
        else:
            self.assertNotContains(response, f'href="{proposal}"')
            self.assertNotContains(response, 'id="document-change-title"')
            self.assertNotContains(response, 'href="#document-change-title"')
        if not obj.attachments:
            self.assertContains(response, "Keine weiteren Anlagen bereitgestellt.")
        else:
            self.assertNotContains(response, "Keine weiteren Anlagen bereitgestellt.")
        return response

    def test_long_readable_documents_have_top_navigation_and_original_links(self):
        for count in (0, 1, 4):
            with self.subTest(count=count):
                obj = self.document(count)
                response = self.assert_detail_navigation(obj)
                self.assertContains(response, "2026/41 · Fassung 7 · Intern bereitgestellt")

    def test_existing_edit_section_is_linked_and_no_number_renders_without_separator(self):
        obj = self.document(2, edit=True, number="")
        response = self.assert_detail_navigation(obj, edit=True)
        self.assertContains(response, "<p>Fassung 7 · Intern bereitgestellt</p>", html=True)
