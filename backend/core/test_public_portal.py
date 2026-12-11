from urllib.parse import parse_qs, urlsplit
import uuid
from django.test import TestCase, RequestFactory, override_settings
from django.urls import path
from django.core.exceptions import ValidationError
from .models import PortalConfiguration, PublicRecord
from .public_portal import api, calendar_feed, detail, index, selection, validate_metadata

urlpatterns = [
    path("", index, name="home"),
    path("informationen/<uuid:record_id>/", detail, name="public_detail"),
    path("kalender.ics", calendar_feed, name="public_calendar"),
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
    @override_settings(ROOT_URLCONF=__name__, SERVER_ROLE="public", ALLOWED_HOSTS=["rat.example.org"])
    def test_calendar_skips_legacy_times_without_losing_scoped_published_events(self):
        PortalConfiguration.objects.create(
            organization_id=self.org, domains=["rat.example.org"], organizations=[str(self.org)],
        )
        self.record.metadata.update(
            starts_at="2026-10-07T22:30:00+00:00", ends_at="2026-10-08T00:00:00+00:00",
            id="Nicht den veröffentlichten Datensatz überschreiben",
            title="Kein Titel aus alten Metadaten",
        )
        self.record.save(update_fields=["metadata"])
        old = [
            PublicRecord.objects.create(id=uuid.uuid4(), organization_id=self.org, kind="meeting",
                                        title=f"Altsitzung {i}", metadata=metadata)
            for i, metadata in enumerate((
                {}, [], ["alter Wert"], {"starts_at": "2026-10-08T18:00:00"},
                {"starts_at": "2026-10-08T18:00:00+02:00", "ends_at": None},
                {"starts_at": "2026-02-31T17:30:00+00:00", "ends_at": "2026-03-01T21:00:00+00:00"},
                {"starts_at": "2026-10-09T18:00:00+02:00", "ends_at": "2026-10-08T20:00:00+02:00"},
            ))
        ]
        other = PublicRecord.objects.create(id=uuid.uuid4(), organization_id=uuid.uuid4(), kind="meeting",
                                            title="Andere Körperschaft", metadata=self.record.metadata)
        for params in ({}, {"von": "2026-10-08", "bis": "2026-10-08"}):
            with self.subTest(params=params):
                response = self.client.get("/kalender.ics", params, HTTP_HOST="rat.example.org")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response["Content-Type"], "text/calendar; charset=utf-8")
                text = response.content.decode()
                self.assertEqual(text.count("\r\nBEGIN:VEVENT\r\n"), 1)
                self.assertIn(f"UID:{self.record.pk}@beschlussmanufaktur", text)
                self.assertIn("DTSTART:20261007T223000Z", text)
                self.assertIn("DTEND:20261008T000000Z", text)
                self.assertIn(f"SUMMARY:{self.record.title}", text)
                self.assertNotIn("Kein Titel aus alten Metadaten", text)
                self.assertNotIn(other.title, text)
                for record in old:
                    self.assertNotIn(record.title, text)
        self.assertContains(self.client.get(f"/informationen/{old[3].pk}/", HTTP_HOST="rat.example.org"), old[3].title)
        old[3].refresh_from_db()
        self.assertEqual(old[3].metadata, {"starts_at": "2026-10-08T18:00:00"})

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

    @override_settings(ROOT_URLCONF=__name__, SERVER_ROLE="public", ALLOWED_HOSTS=["rat.example.org"])
    def test_date_range_excludes_only_undated_or_out_of_scope_records(self):
        PortalConfiguration.objects.create(
            organization_id=self.org, domains=["rat.example.org"], organizations=[str(self.org)],
        )
        self.record.metadata.update(starts_at="2026-10-07T22:30:00+00:00", ends_at="2026-10-08T00:00:00+00:00")
        self.record.save(update_fields=["metadata"])
        old = [
            PublicRecord.objects.create(id=uuid.uuid4(), organization_id=self.org, kind="meeting",
                                        title=f"Altsitzung {i}", metadata=metadata)
            for i, metadata in enumerate((
                {}, [], {"starts_at": None}, {"starts_at": "2026-10-08T18:00:00"},
                {"starts_at": "2026-02-31T17:30:00+00:00"}, {"starts_at": "9999-12-31T23:59:59+00:00"},
            ))
        ]
        other = PublicRecord.objects.create(id=uuid.uuid4(), organization_id=uuid.uuid4(), kind="meeting",
                                            title="Andere Körperschaft", metadata=self.record.metadata)
        for params in ({"von": "2026-10-08"}, {"bis": "2026-10-08"},
                       {"von": "2026-10-08", "bis": "2026-10-08"}, {}):
            with self.subTest(params=params):
                response = self.client.get("/", params, HTTP_HOST="rat.example.org")
                self.assertContains(response, self.record.title)
                self.assertNotContains(response, other.title)
                for record in old:
                    if params:
                        self.assertNotContains(response, record.title)
                    else:
                        self.assertContains(response, record.title)
                if params:
                    data = api(self.rf.get("/", params, HTTP_HOST="rat.example.org"))
                    self.assertContains(data, str(self.record.pk))
                    self.assertNotContains(data, str(other.pk))
                    for record in old:
                        self.assertNotContains(data, str(record.pk))
        for params in ({"von": "2026-10-09", "bis": "2026-10-08"},
                       {"bis": "2026-10-07"}, {"von": "2026-02-31"}):
            with self.subTest(params=params):
                self.assertNotContains(self.client.get("/", params, HTTP_HOST="rat.example.org"), self.record.title)
        self.assertContains(self.client.get(f"/informationen/{old[3].pk}/", HTTP_HOST="rat.example.org"), old[3].title)
        old[3].refresh_from_db()
        self.assertEqual(old[3].metadata, {"starts_at": "2026-10-08T18:00:00"})

    @override_settings(ROOT_URLCONF=__name__, SERVER_ROLE="public", ALLOWED_HOSTS=["rat.example.org"])
    def test_search_summary_removal_and_count_are_host_scoped(self):
        PortalConfiguration.objects.create(
            organization_id=self.org, domains=["rat.example.org"], organizations=[str(self.org)],
        )
        PublicRecord.objects.create(id=self.org, organization_id=self.org, kind="organization",
                                    title="Musterverwaltung")
        PublicRecord.objects.create(id=self.committee, organization_id=self.org, kind="committee",
                                    title="Muster-Ausschuss")
        foreign_org, foreign_committee = uuid.uuid4(), uuid.uuid4()
        PublicRecord.objects.create(id=foreign_committee, organization_id=foreign_org, kind="committee",
                                    title="Fremdes Gremium")
        foreign = PublicRecord.objects.create(id=uuid.uuid4(), organization_id=foreign_org, kind="meeting",
                                               title="Fremde Haushalts-Sitzung", body=self.record.body,
                                               metadata=self.record.metadata)
        for i in range(21):
            PublicRecord.objects.create(id=uuid.uuid4(), organization_id=self.org, kind="meeting",
                                        title=f"Test Sitzung {i:02}", body=self.record.body,
                                        metadata=self.record.metadata)

        host = {"HTTP_HOST": "rat.example.org"}
        params = dict(q="Haushalt", art="meeting", organisation=str(self.org),
                      gremium=str(self.committee), von="2026-10-08", page=2)
        response = self.client.get("/", params, **host)
        self.assertContains(response, '<details class="bm-public-more-filters" open>')
        self.assertContains(response, "22 Treffer")
        self.assertContains(response, "Seite 2 von 2")
        self.assertNotContains(response, foreign.title)
        self.assertContains(response, "Filter Gremium: Muster-Ausschuss entfernen")
        self.assertContains(response, "Filter Sitzungsdatum von: 08.10.2026 entfernen")
        result = response.context["page"][0]
        self.assertContains(response, f'href="/informationen/{result.pk}/"', count=1)
        for chip in response.context["active_filters"]:
            values = parse_qs(urlsplit(chip["href"]).query)
            self.assertNotIn("page", values)
            self.assertEqual(len(values), len(params) - 2)
        without_committee = next(x["href"] for x in response.context["active_filters"] if x["label"] == "Gremium")
        self.assertEqual(parse_qs(urlsplit(without_committee).query), {
            "q": ["Haushalt"], "art": ["meeting"], "organisation": [str(self.org)], "von": ["2026-10-08"],
        })
        removed = self.client.get("/" + without_committee, **host)
        self.assertContains(removed, "22 Treffer")
        self.assertNotContains(removed, "Filter Gremium:")
        self.assertEqual(self.client.get(f"/informationen/{foreign.pk}/", **host).status_code, 404)
        forged = self.client.get("/", {"gremium": str(foreign_committee)}, **host)
        self.assertContains(forged, "0 Treffer")
        self.assertContains(forged, "Filter Gremium: Auswahl nicht verfügbar entfernen")
        self.assertNotContains(forged, "Fremdes Gremium")

        # Removing a published record also removes its result, count and detail.
        withdrawn_id = self.record.pk
        self.record.delete()
        self.assertContains(self.client.get("/" + without_committee, **host), "21 Treffer")
        self.assertEqual(self.client.get(f"/informationen/{withdrawn_id}/", **host).status_code, 404)

    @override_settings(ROOT_URLCONF=__name__, SERVER_ROLE="public")
    def test_primary_search_keeps_query_and_invalid_filter_visible(self):
        response = self.client.get("/", {"q": "<Kein-Treffer>", "art": "minutes"})
        self.assertContains(response, '<details class="bm-public-more-filters">')
        self.assertContains(response, "0 Treffer")
        self.assertContains(response, "&lt;Kein-Treffer&gt;")
        self.assertNotContains(response, "<Kein-Treffer>")
        self.assertContains(response, "Keine passenden Veröffentlichungen")
        self.assertNotContains(response, "Seite 1 von 1")
        incompatible = self.client.get("/", {"q": "Haushalt", "art": "minutes", "von": "2026-02-31"})
        self.assertContains(incompatible, "Filter Sitzungsdatum von: Ungültiges Datum entfernen")
        self.assertContains(incompatible, "Für diese Dokumentart entfernen Sie Gremium und Sitzungsdatum")
        self.assertContains(incompatible, 'value="Haushalt"')
        self.assertContains(incompatible, '<option value="minutes" selected>Niederschriften</option>', html=True)
