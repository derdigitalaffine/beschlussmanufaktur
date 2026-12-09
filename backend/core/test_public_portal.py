import uuid
from django.test import TestCase, RequestFactory, override_settings
from django.urls import path
from django.core.exceptions import ValidationError
from .models import PortalConfiguration, PublicRecord
from .public_portal import api, calendar_feed, detail, index, selection, validate_metadata

urlpatterns = [
    path("", index, name="home"),
    path("informationen/<uuid:record_id>/", detail, name="public_detail"),
]

class PortalTests(TestCase):
    def setUp(self):
        self.org=uuid.uuid4();self.committee=uuid.uuid4();self.rf=RequestFactory()
        self.record=PublicRecord.objects.create(id=uuid.uuid4(),organization_id=self.org,kind='meeting',title='Rat öffentlich',body='Öffentlicher Haushaltsplan',metadata={'starts_at':'2026-10-08T18:00:00+02:00','ends_at':'2026-10-08T20:00:00+02:00','location':'Saal\nBEGIN:VEVENT','committee_id':str(self.committee)})
    def test_search_and_filters(self):
        for params in [{'q':'Haushalt'},{'organisation':str(self.org),'gremium':str(self.committee)},{'von':'2026-10-08','bis':'2026-10-08'}]:self.assertEqual(list(selection(self.rf.get('/',params))),[self.record])
        for params in [{'organisation':'invalid'},{'von':'2026-02-30'},{'bis':'2026-10-07'},{'art':'password'}]:self.assertFalse(selection(self.rf.get('/',params)).exists())
    def test_calendar_escaped_and_api_allowlist(self):
        data=calendar_feed(self.rf.get('/')).content.decode();self.assertEqual(data.count('\r\nBEGIN:VEVENT\r\n'),1);self.assertIn('DTSTART:20261008T160000Z',data)
        response=api(self.rf.get('/'));self.assertNotIn(b'password',response.content);self.assertIn(b'bm-public-v1',response.content)
    def test_metadata_rejects_extra_private_fields_and_naive_time(self):
        with self.assertRaises(ValidationError):validate_metadata({'private':'secret'},'meeting')
        with self.assertRaises(ValidationError):validate_metadata(dict(self.record.metadata,starts_at='2026-10-08T18:00:00'),'meeting')


    @override_settings(ROOT_URLCONF=__name__, SERVER_ROLE="public", ALLOWED_HOSTS=["rat.example.org"])
    def test_public_filter_options_survive_search_and_empty_results_within_host_scope(self):
        PortalConfiguration.objects.create(
            organization_id=self.org, domains=["rat.example.org"], organizations=[str(self.org)],
        )
        other_org, other_committee, alternate_committee = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        for pk, org, kind, title in (
            (self.org, self.org, "organization", "Musterstadt"),
            (self.committee, self.org, "committee", "Bauausschuss"),
            (alternate_committee, self.org, "committee", "Finanzausschuss"),
            (other_org, other_org, "organization", "Fremde Körperschaft"),
            (other_committee, other_org, "committee", "Fremder Ausschuss"),
        ):
            PublicRecord.objects.create(id=pk, organization_id=org, kind=kind, title=title)
        filters = {
            "organisation": str(self.org), "gremium": str(self.committee),
            "art": "meeting", "von": "2026-10-08", "bis": "2026-10-08",
        }
        for query, found in (("Haushalt", True), ("Kein-Treffer", False)):
            with self.subTest(query=query):
                response = self.client.get("/", {**filters, "q": query}, HTTP_HOST="rat.example.org")
                self.assertContains(response, f'<option value="{self.org}" selected>Musterstadt</option>', html=True)
                self.assertContains(response, f'<option value="{self.committee}" selected>Bauausschuss</option>', html=True)
                self.assertContains(response, "Finanzausschuss")
                self.assertNotContains(response, "Fremde Körperschaft")
                self.assertNotContains(response, "Fremder Ausschuss")
                self.assertEqual(self.record.title in response.content.decode(), found)
        foreign = self.client.get("/", {"organisation": str(other_org)}, HTTP_HOST="rat.example.org")
        self.assertNotContains(foreign, "Fremde Körperschaft")
        self.assertContains(foreign, "Musterstadt")
        self.assertEqual(len(foreign.context["page"]), 0)

    @override_settings(ROOT_URLCONF=__name__, SERVER_ROLE="public")
    def test_public_meeting_uses_the_local_date_and_a_machine_readable_time(self):
        self.record.metadata.update(
            starts_at="2026-10-07T22:30:00+00:00", ends_at="2026-10-08T00:00:00+00:00",
            location="Rathaus <Saal>",
        )
        self.record.save(update_fields=["metadata"])
        urls = [
            ("/", {"von": "2026-10-08", "bis": "2026-10-08"}),
            (f"/informationen/{self.record.pk}/", {}),
        ]
        for url, params in urls:
            with self.subTest(url=url):
                response = self.client.get(url, params)
                self.assertContains(response, '<span class="bm-public-kind">Sitzung</span>', html=True)
                self.assertContains(
                    response, '<time datetime="2026-10-08T00:30:00+02:00">08.10.2026, 00:30 Uhr</time>', html=True,
                )
                self.assertContains(response, "Rathaus &lt;Saal&gt;")
                self.assertNotContains(response, "2026-10-07T22:30:00")

    @override_settings(ROOT_URLCONF=__name__, SERVER_ROLE="public")
    def test_older_meetings_without_a_trustworthy_timestamp_are_still_readable(self):
        for metadata in ({}, {"starts_at": "2026-10-08T18:00:00", "location": "Ungeprüfter Ort"},
                         {"starts_at": "2026-02-31T17:30:00+00:00"}):
            with self.subTest(metadata=metadata):
                self.record.metadata = metadata
                self.record.save(update_fields=["metadata"])
                response = self.client.get(f"/informationen/{self.record.pk}/")
                self.assertContains(response, self.record.title)
                self.assertContains(response, '<span class="bm-public-kind">Sitzung</span>', html=True)
                self.assertNotContains(response, "<time")
                self.assertNotContains(response, "Ungeprüfter Ort")
