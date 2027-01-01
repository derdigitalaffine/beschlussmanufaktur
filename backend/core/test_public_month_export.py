"""The existing public month view links to precisely its valid ICS selection."""
from html import unescape
import re
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from django.test import TestCase, override_settings
from django.urls import path

from .models import PortalConfiguration, PublicRecord
from .public_portal import calendar_feed, calendar_month, detail, index


urlpatterns = [
    path("", index, name="home"),
    path("informationen/<uuid:record_id>/", detail, name="public_detail"),
    path("kalender.ics", calendar_feed, name="public_calendar"),
    path("kalender/", calendar_month, name="public_calendar_month"),
]


@override_settings(ROOT_URLCONF=__name__, SERVER_ROLE="public", TIME_ZONE="Europe/Berlin",
                   ALLOWED_HOSTS=["rat.example.invalid", "fremd.example.invalid"])
class PublicMonthExportTests(TestCase):
    def setUp(self):
        self.org, self.other, self.foreign = uuid4(), uuid4(), uuid4()
        self.host = {"HTTP_HOST": "rat.example.invalid"}
        self.foreign_host = {"HTTP_HOST": "fremd.example.invalid"}
        PortalConfiguration.objects.create(
            organization_id=self.org, domains=["rat.example.invalid"],
            organizations=[str(self.org), str(self.other)],
        )
        PortalConfiguration.objects.create(
            organization_id=self.foreign, domains=["fremd.example.invalid"],
            organizations=[str(self.foreign)],
        )
        for org, title in ((self.org, "Fiktiver Rat A"), (self.other, "Fiktiver Rat B"),
                           (self.foreign, "Fiktiver fremder Rat")):
            PublicRecord.objects.create(id=org, organization_id=org, kind="organization", title=title)

    def publish(self, title, start, end, org=None):
        return PublicRecord.objects.create(
            id=uuid4(), organization_id=org or self.org, kind="meeting",
            title=title, metadata={"starts_at": start, "ends_at": end, "location": "Fiktiver Saal"},
        )

    def ids(self, ics):
        self.assertEqual(ics.status_code, 200)
        self.assertEqual(ics.headers["Content-Type"], "text/calendar; charset=utf-8")
        return set(re.findall(r"^UID:([0-9a-f-]+)@beschlussmanufaktur\r?$",
                              ics.content.decode(), re.MULTILINE))

    def month_export(self, params, expected_dates, expected, host=None):
        host = host or self.host
        page = self.client.get("/kalender/", params, **host)
        self.assertEqual(page.status_code, 200)
        page_ids = {str(rec.pk) for group in page.context["groups"] for rec in group["records"]}
        self.assertEqual(page_ids, {str(obj.pk) for obj in expected})
        links = re.findall(r'href="(/kalender\.ics\?[^"]*)"', page.content.decode())
        self.assertEqual(len(links), 1)
        link = unescape(links[0])
        self.assertEqual(link, page.context["month_export_url"])
        expected_params = {"von": [expected_dates[0]], "bis": [expected_dates[1]]}
        if params.get("organisation"):
            expected_params["organisation"] = [params["organisation"]]
        self.assertEqual(parse_qs(urlsplit(link).query), expected_params)
        self.assertContains(page, 'href="/kalender.ics"', count=1)
        self.assertContains(page, "Sitzungstermine der Monatsauswahl als Kalenderdatei (ICS)", count=1)
        export = self.client.get(link, **host)
        self.assertEqual(self.ids(export), page_ids)
        return page, export

    def test_existing_month_filters_and_export_use_same_local_month_org_and_host(self):
        first = self.publish("Fiktiver Monatsanfang", "2026-10-31T23:15:00Z", "2026-11-01T00:15:00Z")
        last = self.publish("Fiktives Monatsende", "2026-11-30T22:30:00Z", "2026-11-30T23:45:00Z")
        previous = self.publish("Fiktiver Vormonat", "2026-10-31T22:15:00Z", "2026-10-31T22:45:00Z")
        next_month = self.publish("Fiktiver Folgemonat", "2026-11-30T23:15:00Z", "2026-12-01T00:15:00Z")
        other = self.publish("Fiktiver anderer Rat", "2026-11-02T18:00:00Z", "2026-11-02T19:00:00Z", self.other)
        foreign = self.publish("Fiktiver Fremdhost", "2026-11-02T18:00:00Z", "2026-11-02T19:00:00Z", self.foreign)
        self.publish("Fiktiver unbrauchbarer Termin", "2026-11-03T18:00:00Z", "2026-11-03T17:00:00Z")
        expected_dates = ("2026-11-01", "2026-11-30")
        all_page, all_export = self.month_export({"monat": "2026-11"}, expected_dates, [first, last, other])
        self.assertContains(all_export, "DTSTART:20261031T231500Z")
        self.month_export({"monat": "2026-11", "organisation": str(self.org)}, expected_dates, [first, last])
        self.month_export({"monat": "2026-11", "organisation": str(self.other)}, expected_dates, [other])
        self.month_export({"monat": "2026-11"}, expected_dates, [foreign], self.foreign_host)
        self.assertEqual(self.ids(self.client.get("/kalender.ics", **self.host)),
                         {str(x.pk) for x in (first, last, previous, next_month, other)})
        self.assertContains(all_page, "kann die Datei unvollständig sein.")

    def test_year_boundary_and_leap_month_link_uses_last_local_day(self):
        new_year = self.publish("Fiktiver Jahresanfang", "2026-12-31T23:15:00Z", "2027-01-01T00:15:00Z")
        last_leap = self.publish("Fiktiver Schalttag", "2028-02-29T22:50:00Z", "2028-02-29T23:20:00Z")
        self.publish("Fiktiver Märztermin", "2028-02-29T23:30:00Z", "2028-03-01T00:00:00Z")
        self.month_export({"monat": "2027-01"}, ("2027-01-01", "2027-01-31"), [new_year])
        self.month_export({"monat": "2028-02"}, ("2028-02-01", "2028-02-29"), [last_leap])

    def test_empty_and_invalid_selection_keep_only_global_export_and_shared_bounds(self):
        self.publish("Fiktiver Termin", "2026-11-01T13:00:00Z", "2026-11-01T14:00:00Z")
        for params in (
            {"monat": "2027-06"},
            {"monat": "2026-11", "organisation": str(self.foreign)},
            {"monat": "ungültig"},
            {"monat": "ungültig", "organisation": str(self.foreign)},
        ):
            with self.subTest(params=params):
                page = self.client.get("/kalender/", params, **self.host)
                self.assertEqual(page.status_code, 200)
                self.assertFalse(page.context["month_export_url"])
                self.assertContains(page, 'href="/kalender.ics"', count=1)
                self.assertNotContains(page, 'href="/kalender.ics?')
        with patch("core.public_portal._ICS_EVENT_LIMIT", 7), patch("core.public_portal._ICS_CANDIDATE_LIMIT", 19):
            page = self.client.get("/kalender/", {"monat": "2026-11"}, **self.host)
            self.assertContains(page, "höchstens 7 gültige Termine aus bis zu 19 passenden Einträgen")
