import uuid
from django.test import TestCase, override_settings
from django.urls import path, reverse

from . import public_portal, replica_views
from .models import PortalConfiguration, PublicRecord


urlpatterns = [
    path("", public_portal.index, name="home"),
    path("informationen/<uuid:record_id>/", public_portal.detail, name="public_detail"),
    path("dokumente/<uuid:document_id>/anlagen/<uuid:asset_id>/",
         replica_views.asset, name="replica_asset"),
    path("dokumente/<uuid:document_id>/export/<str:format>/",
         replica_views.document_export, name="replica_export"),
]


@override_settings(ROOT_URLCONF=__name__, SERVER_ROLE="public",
                   ALLOWED_HOSTS=["rat.example.org"])
class PublicAttachmentListTests(TestCase):
    def setUp(self):
        org = uuid.uuid4()
        PortalConfiguration.objects.create(
            organization_id=org, domains=["rat.example.org"],
            organizations=[str(org)],
        )
        self.record = PublicRecord.objects.create(
            id=uuid.uuid4(), organization_id=org, kind="template",
            title="Synthetische veröffentlichte Vorlage", body="Öffentlicher Text",
        )

    def render_attachments(self, attachments):
        self.record.attachments = attachments
        self.record.save(update_fields=["attachments"])
        return self.client.get(reverse("public_detail", args=[self.record.pk]),
                               HTTP_HOST="rat.example.org")

    def link(self, asset, number):
        url = reverse("replica_asset", args=[self.record.pk, asset["id"]])
        return f'<a href="{url}">Anlage {number}: {asset["name"]}</a>'

    def test_equal_filenames_have_distinct_visible_number_and_unchanged_urls(self):
        assets = [
            {"id": str(uuid.uuid4()), "name": "Lageplan.pdf"},
            {"id": str(uuid.uuid4()), "name": "Lageplan.pdf"},
            {"id": str(uuid.uuid4()), "name": "Übersicht-" + "L" * 150 + ".pdf"},
        ]
        response = self.render_attachments(assets)
        self.assertContains(response, "Veröffentlichte Anlagen (3)", count=1)
        contents = response.content.decode()
        positions = []
        for number, asset in enumerate(assets, 1):
            link = self.link(asset, number)
            self.assertContains(response, link, count=1, html=True)
            positions.append(contents.index(link))
        self.assertEqual(positions, sorted(positions))
        self.assertContains(response, "ux-public-detail.css", count=1)
        self.assertContains(response, reverse("replica_export", args=[self.record.pk, "pdf"]),
                            count=1)
        self.assertContains(response, reverse("replica_export", args=[self.record.pk, "docx"]),
                            count=1)

    def test_single_and_empty_list(self):
        asset = {"id": str(uuid.uuid4()), "name": "Übersicht.pdf"}
        response = self.render_attachments([asset])
        self.assertContains(response, "Veröffentlichte Anlagen (1)", count=1)
        self.assertContains(response, self.link(asset, 1), count=1, html=True)
        response = self.render_attachments([])
        self.assertNotContains(response, "public-attachments-heading")
        self.assertNotContains(response, "bm-public-attachment-list")
