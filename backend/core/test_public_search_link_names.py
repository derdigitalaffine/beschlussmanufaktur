"""Existing public document type is included in every result's accessible name."""
import re
from uuid import uuid4

from django.test import TestCase, override_settings
from django.urls import reverse

from .models import PortalConfiguration, PublicRecord
from .test_public_portal import urlpatterns


@override_settings(ROOT_URLCONF=__name__, SERVER_ROLE="public", ALLOWED_HOSTS=["rat.example.org"])
class PublicSearchLinkNameTests(TestCase):
    def setUp(self):
        org = uuid4()
        PortalConfiguration.objects.create(organization_id=org,
            domains=["rat.example.org"], organizations=[str(org)])
        self.title = "Fiktiver gemeinsamer Betreff"
        self.labels = {
            "meeting": "Sitzung", "template": "Vorlage", "minutes": "Niederschrift",
            "committee": "Gremium", "organization": "Körperschaft", "person": "Person",
        }
        self.records = {
            kind: PublicRecord.objects.create(id=uuid4(), organization_id=org, kind=kind,
                title=self.title, body="Fiktiver öffentlicher Testtext")
            for kind in self.labels
        }
        self.dated = PublicRecord.objects.create(id=uuid4(), organization_id=org, kind="meeting",
            title=self.title, metadata={"starts_at": "2099-01-15T10:15:00+01:00",
                "ends_at": "2099-01-15T12:15:00+01:00", "location": "Fiktiver Ratssaal"})
        self.foreign = PublicRecord.objects.create(id=uuid4(), organization_id=uuid4(), kind="template",
            title=self.title, body="Nicht im gewählten öffentlichen Host")

    def get(self, url, params=None):
        response = self.client.get(url, params or {}, HTTP_HOST="rat.example.org")
        self.assertEqual(response.status_code, 200)
        return response

    def assert_name(self, response, record, prefix="public-result", returned=False, dated=False):
        link = "public-search-return" if returned else f"{prefix}-link-{record.pk}"
        badge = f"{prefix}-kind-{record.pk}"
        metadata = f" {prefix}-time-{record.pk}" if dated else ""
        self.assertContains(response, f'id="{link}"', count=1)
        self.assertContains(response, f'aria-labelledby="{link} {badge}{metadata}"', count=1)
        self.assertContains(response, f'<span class="bm-public-kind" id="{badge}">{self.labels[record.kind]}</span>', count=1, html=True)
        if dated:
            self.assertContains(response, f'id="{prefix}-time-{record.pk}"', count=1)
        else:
            self.assertNotContains(response, f'id="{prefix}-time-{record.pk}"')

    def test_six_types_undated_and_dated_results_and_unique_upcoming_ids(self):
        response = self.get("/", {"q": self.title})
        self.assertEqual(response.context["page"].paginator.count, 7)
        for record in self.records.values():
            self.assert_name(response, record)
        self.assert_name(response, self.dated, dated=True)
        self.assertNotContains(response, str(self.foreign.pk))
        self.assertNotContains(response, self.foreign.body)
        home = self.get("/")
        self.assert_name(home, self.dated, prefix="public-upcoming", dated=True)
        self.assert_name(home, self.dated, dated=True)
        ids = re.findall(r' id="(public-(?:upcoming|result)-(?:link|kind|time)-[^"]+)"', home.content.decode())
        self.assertEqual(len(ids), len(set(ids)))

    def test_actual_detail_return_keeps_one_named_target_and_original_filters(self):
        record = self.records["minutes"]
        search = self.get("/", {"q": self.title, "art": "minutes"})
        html = search.content.decode()
        match = re.search(r'href="([^"]+)" aria-labelledby="public-result-link-' + str(record.pk), html)
        self.assertIsNotNone(match)
        from html import unescape
        detail = self.get(unescape(match.group(1)))
        back = detail.context["search_return_url"]
        self.assertIn("#public-search-return", back)
        returned = self.get(back.split("#", 1)[0])
        self.assert_name(returned, record, returned=True)
        self.assertNotContains(returned, f'id="public-result-link-{record.pk}"')
        self.assertEqual(returned.context["page"].paginator.count, 1)
        self.assertEqual(returned.context["filters"]["q"], self.title)
        self.assertEqual(returned.context["filters"]["art"], "minutes")
