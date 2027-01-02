from datetime import UTC, datetime
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit
import uuid
from html import unescape
import re
from django.test import TestCase, RequestFactory, override_settings
from django.urls import path
from django.core.exceptions import ValidationError
from .models import PortalConfiguration, PublicRecord
from .public_portal import api, calendar_feed, calendar_month, detail, index, selection, validate_metadata

urlpatterns = [
    path("", index, name="home"),
    path("informationen/<uuid:record_id>/", detail, name="public_detail"),
    path("kalender.ics", calendar_feed, name="public_calendar"),
    path("kalender/", calendar_month, name="public_calendar_month"),
]

class PortalTests(TestCase):
    def setUp(self):
        self.org=uuid.uuid4();self.committee=uuid.uuid4();self.rf=RequestFactory()
        self.record=PublicRecord.objects.create(id=uuid.uuid4(),organization_id=self.org,kind='meeting',title='Rat öffentlich',body='Öffentlicher Haushaltsplan',metadata={'starts_at':'2026-10-08T18:00:00+02:00','ends_at':'2026-10-08T20:00:00+02:00','location':'Saal\nBEGIN:VEVENT','committee_id':str(self.committee)})

    @override_settings(ROOT_URLCONF=__name__, SERVER_ROLE="public", ALLOWED_HOSTS=["rat.example.org"])
    def test_search_orders_fallback_hour_before_pagination(self):
        PortalConfiguration.objects.create(
            organization_id=self.org, domains=["rat.example.org"], organizations=[str(self.org)],
        )

        def publish(label, start, org=None):
            return PublicRecord.objects.create(
                id=uuid.uuid4(), organization_id=org or self.org, kind="meeting",
                title="Herbst " + label, metadata={"starts_at": start},
            )

        for minute in range(19):
            publish(str(minute), f"2026-10-25T01:{minute:02d}:00+02:00")
        early = publish("Z", "2026-10-25T02:45:00+02:00")
        late = publish("A", "2026-10-25T02:15:00+01:00")
        same = publish("B", "2026-10-25T01:15:00Z")
        invalid = publish("Alt", "2026-02-31T12:00:00Z")
        publish("Fremd", "2026-10-25T00:01:00Z", uuid.uuid4())

        def hits(page, **filters):
            response = self.client.get("/", {"q": "Herbst", "page": page, **filters},
                                       HTTP_HOST="rat.example.org")
            return list(response.context["page"])

        self.assertEqual(hits(1)[-1], early)
        self.assertEqual(hits(2), [late, same, invalid])
        self.assertEqual(hits(2, von="2026-10-25", bis="2026-10-25",
                              organisation=str(self.org)), [late, same])

    @override_settings(ROOT_URLCONF=__name__, SERVER_ROLE="public", ALLOWED_HOSTS=["rat.example.org"])
    def test_repeated_local_meeting_times_show_offsets_on_all_public_surfaces(self):
        PortalConfiguration.objects.create(
            organization_id=self.org, domains=["rat.example.org"], organizations=[str(self.org)],
        )

        def publish(start, end, title="Synthetische Herbstsitzung", org=None):
            metadata = {
                "starts_at": start, "ends_at": end, "location": "Ratssaal",
                "committee_id": str(self.committee),
            }
            validate_metadata(metadata, "meeting")
            return PublicRecord.objects.create(
                id=uuid.uuid4(), organization_id=org or self.org,
                kind="meeting", title=title, body="", metadata=metadata,
            )

        first = publish("2026-10-25T00:30:00Z", "2026-10-25T00:40:00Z")
        second = publish("2026-10-25T01:30:00Z", "2026-10-25T01:40:00Z")
        normal = publish("2026-10-25T09:00:00Z", "2026-10-25T09:10:00Z")
        spring = publish("2026-03-29T01:30:00Z", "2026-03-29T01:40:00Z")
        foreign = publish("2026-10-25T00:30:00Z", "2026-10-25T00:40:00Z",
                          title="Nicht für diesen Host", org=uuid.uuid4())
        self.record.delete()

        def page(url, params=None):
            return self.client.get(url, params or {}, HTTP_HOST="rat.example.org")

        def detail_url(record):
            return f"/informationen/{record.pk}/"

        with patch("core.public_portal.timezone.now", return_value=datetime(2026, 10, 25, tzinfo=UTC)):
            home = page("/")
        upcoming = home.content.decode().split('aria-labelledby="public-upcoming-heading">', 1)[1].split("</section>", 1)[0]
        search = page("/", {"q": first.title, "art": "meeting"})
        month = page("/kalender/", {"monat": "2026-10"})
        for offset, record in (("+02:00", first), ("+01:00", second)):
            date_time = f"2026-10-25T02:30:00{offset}"
            time_element = f'<time datetime="{date_time}">25.10.2026, 02:30 Uhr (UTC{offset})</time>'
            self.assertIn(time_element, upcoming)
            self.assertNotIn(foreign.title, upcoming)
            for response in (search, page(detail_url(record))):
                self.assertContains(response, time_element, count=1, html=True)
                self.assertNotContains(response, foreign.title)
            self.assertContains(
                month, f'<span id="public-meeting-context-{record.pk}"><time datetime="{date_time}">'
                f'02:30 Uhr (UTC{offset})</time> · Ratssaal</span>', count=1, html=True,
            )
            self.assertContains(month, f'aria-labelledby="public-calendar-link-{record.pk} public-day-2026-10-25 public-meeting-context-{record.pk}"')

        # Identical visible titles still get distinct accessible names in both lists.
        # The same public record can also occur in both lists on the home page.
        home_html = home.content.decode()
        home_ids = re.findall(r' id="(public-(?:upcoming|result)-(?:link|time)-[^"]+)"', home_html)
        self.assertEqual(len(home_ids), len(set(home_ids)))
        search_html = search.content.decode()
        for record, offset in ((first, "+02:00"), (second, "+01:00")):
            timestamp = f'<time datetime="2026-10-25T02:30:00{offset}">25.10.2026, 02:30 Uhr (UTC{offset})</time>'
            for prefix, rendered in (("public-upcoming", home_html), ("public-result", search_html)):
                link_id = f"{prefix}-link-{record.pk}"
                time_id = f"{prefix}-time-{record.pk}"
                self.assertIn(f'id="{link_id}"', rendered)
                self.assertIn(f'aria-labelledby="{link_id} {time_id}">{record.title}</a>', rendered)
                self.assertIn(f'<span id="{time_id}">{timestamp} · Ratssaal</span>', rendered)

        returned = page("/", {"q": first.title, "art": "meeting", "zum_treffer": str(first.pk)})
        self.assertContains(returned, 'id="public-search-return"', count=1)
        self.assertContains(returned, f'aria-labelledby="public-search-return public-result-time-{first.pk}"')
        self.assertNotContains(returned, f'id="public-result-link-{first.pk}"')

        self.assertNotContains(month, foreign.title)
        self.assertEqual(page(detail_url(foreign)).status_code, 404)
        self.assertContains(page(detail_url(normal)), "10:00 Uhr</time>")
        self.assertContains(page(detail_url(spring)), "03:30 Uhr</time>")
        ics = page("/kalender.ics")
        self.assertContains(ics, "DTSTART:20261025T003000Z", count=1)
        self.assertContains(ics, "DTSTART:20261025T013000Z", count=1)
        self.assertNotContains(ics, "(UTC")

    @override_settings(ROOT_URLCONF=__name__, SERVER_ROLE="public", ALLOWED_HOSTS=["rat.example.org"])
    def test_search_cards_show_only_readable_preview_text(self):
        PortalConfiguration.objects.create(organization_id=self.org, domains=["rat.example.org"],
                                           organizations=[str(self.org)])
        self.record.body = (
            "## Thema **Haushalt**\n\n- Erster Punkt\n- [Lesefassung](https://example.org/a)"
            "\n\n&lt;Zusatz&gt;\n\n" + "Langer Auszug " * 300
        )
        self.record.save(update_fields=["body"])
        empty = PublicRecord.objects.create(id=uuid.uuid4(), organization_id=self.org, kind="committee",
                                            title="Nur Titel", body="---")
        foreign = PublicRecord.objects.create(id=uuid.uuid4(), organization_id=uuid.uuid4(), kind="meeting",
                                              title="Fremder Treffer", body="Haushalt Fremdtext")
        response = self.client.get("/", {"q": "Haushalt"}, HTTP_HOST="rat.example.org")
        self.assertContains(response, "Thema Haushalt Erster Punkt Lesefassung &lt;Zusatz&gt;")
        self.assertNotContains(response, "https://example.org/a")
        self.assertNotContains(response, "## Thema")
        self.assertNotContains(response, "Fremdtext")
        rendered = response.content.decode()
        snippet_match = re.search(
            r'<p class="bm-public-excerpt"><strong>Fundstelle:</strong> ([^<]+)</p>', rendered,
        )
        self.assertIsNotNone(snippet_match)
        snippet = snippet_match.group(1)
        self.assertTrue(unescape(snippet).endswith("…"))
        self.assertLessEqual(len(unescape(snippet)), 240)
        title_only = self.client.get("/", {"q": empty.title}, HTTP_HOST="rat.example.org")
        self.assertContains(title_only, empty.title)
        self.assertNotContains(title_only, 'class="bm-public-excerpt"')
        self.assertEqual(self.client.get(f"/informationen/{foreign.pk}/", HTTP_HOST="rat.example.org").status_code, 404)
        detail_response = self.client.get(f"/informationen/{self.record.pk}/", HTTP_HOST="rat.example.org")
        self.assertContains(detail_response, '<strong>Haushalt</strong>')
        self.assertContains(detail_response, 'href="https://example.org/a"')

    @override_settings(ROOT_URLCONF=__name__, SERVER_ROLE="public", ALLOWED_HOSTS=["rat.example.org"])
    def test_search_hit_deep_in_public_body_has_a_labelled_match(self):
        PortalConfiguration.objects.create(
            organization_id=self.org, domains=["rat.example.org"], organizations=[str(self.org)],
        )
        lead = "Öffentliche Einleitung ohne Suchbezug. "
        self.record.body = lead * 80 + "TiefesStichwort"
        self.record.save(update_fields=["body"])
        search = self.client.get("/", {"q": "TiefesStichwort"}, HTTP_HOST="rat.example.org")
        self.assertContains(search, self.record.title)
        self.assertContains(search, '<p class="bm-public-excerpt"><strong>Fundstelle:</strong> ')
        paragraph = re.search(r'<p class="bm-public-excerpt">(.*?)</p>', search.content.decode()).group(1)
        self.assertIn("TiefesStichwort", paragraph)
        self.assertIn("…", paragraph)
        self.assertContains(self.client.get(f"/informationen/{self.record.pk}/",
                                            HTTP_HOST="rat.example.org"), "TiefesStichwort")

    @override_settings(ROOT_URLCONF=__name__, SERVER_ROLE="public", ALLOWED_HOSTS=["rat.example.org", "fremd.example.org"])
    def test_upcoming_home_is_scoped_and_ordered_by_instant(self):
        other_org = uuid.uuid4()
        for host, org in (("rat.example.org", self.org), ("fremd.example.org", other_org)):
            PortalConfiguration.objects.create(organization_id=org, domains=[host], organizations=[str(org)])

        def meeting(number, start, *, org=None, kind="meeting", end="2026-11-02T18:00:00+00:00"):
            return PublicRecord.objects.create(
                id=uuid.UUID(int=number), organization_id=org or self.org, kind=kind,
                title=f"Synthetischer Termin {number:02}",
                metadata={"starts_at": start, "ends_at": end, "location": "Rathaus <Saal>"},
            )

        past = meeting(19, "2026-10-24T21:59:59+00:00")
        latter = meeting(22, "2026-10-24T22:30:00+00:00")
        earlier = meeting(21, "2026-10-25T00:30:00+02:00")
        fold_first = meeting(23, "2026-10-25T02:45:00+02:00")
        fold_second = meeting(24, "2026-10-25T02:15:00+01:00")
        last = meeting(25, "2026-10-26T08:00:00+01:00")
        overflow = meeting(26, "2026-10-26T09:00:00+01:00")
        naive = meeting(27, "2026-10-25T03:30:00")
        malformed = meeting(28, "2026-10-43T03:30:00Z")
        foreign = meeting(29, "2026-10-24T22:15:00+00:00", org=other_org)
        other_kind = meeting(30, "2026-10-24T22:15:00+00:00", kind="minutes")
        backward = meeting(31, "2026-10-24T22:15:00+00:00", end="2026-10-24T22:00:00+00:00")
        withdrawn = meeting(32, "2026-10-24T22:00:01+00:00")
        withdrawn_id = withdrawn.pk
        withdrawn.delete()

        with patch("core.public_portal.timezone.now", return_value=datetime(2026, 10, 24, 22, tzinfo=UTC)):
            response = self.client.get("/", HTTP_HOST="rat.example.org")
            foreign_response = self.client.get("/", HTTP_HOST="fremd.example.org")
            search = self.client.get("/", {"q": past.title}, HTTP_HOST="rat.example.org")
        expected = [earlier, latter, fold_first, fold_second, last]
        self.assertEqual(list(response.context["upcoming_meetings"]), expected)
        section = response.content.decode().split('aria-labelledby="public-upcoming-heading">', 1)[1].split('</section>', 1)[0]
        for entry in expected:
            self.assertIn(f'href="/informationen/{entry.pk}/"', section)
        self.assertIn("25.10.2026, 00:30 Uhr", section)
        self.assertIn("Rathaus &lt;Saal&gt;", section)
        self.assertIn("Alle Sitzungen", section)
        self.assertIn("/kalender.ics", section)
        for entry in (past, overflow, naive, malformed, foreign, other_kind, backward):
            self.assertNotIn(entry.title, section)
        self.assertEqual(list(foreign_response.context["upcoming_meetings"]), [foreign])
        self.assertNotContains(search, "Nächste Sitzungen")
        self.assertContains(search, past.title)
        self.assertEqual(self.client.get(f"/informationen/{foreign.pk}/", HTTP_HOST="rat.example.org").status_code, 404)
        self.assertEqual(self.client.get(f"/informationen/{withdrawn_id}/", HTTP_HOST="rat.example.org").status_code, 404)

    @override_settings(ROOT_URLCONF=__name__, SERVER_ROLE="public", ALLOWED_HOSTS=["rat.example.org"])
    def test_upcoming_empty_keeps_search_and_calendar(self):
        PortalConfiguration.objects.create(organization_id=self.org, domains=["rat.example.org"],
                                           organizations=[str(self.org)])
        with patch("core.public_portal.timezone.now", return_value=datetime(2026, 12, 1, tzinfo=UTC)):
            response = self.client.get("/", HTTP_HOST="rat.example.org")
        self.assertContains(response, "Es sind derzeit keine kommenden Sitzungstermine veröffentlicht.")
        self.assertContains(response, "Veröffentlichungen recherchieren")
        self.assertContains(self.client.get("/kalender.ics", HTTP_HOST="rat.example.org"), "DTSTART:20261008T160000Z")

    @override_settings(ROOT_URLCONF=__name__, SERVER_ROLE="public", ALLOWED_HOSTS=["rat.example.org"])
    def test_calendar_download_offered_once_and_only_in_meeting_context(self):
        PortalConfiguration.objects.create(organization_id=self.org, domains=["rat.example.org"],
                                           organizations=[str(self.org)])
        host = {"HTTP_HOST": "rat.example.org"}
        home = self.client.get("/", **host)
        self.assertContains(home, 'href="/kalender.ics"', count=1)
        self.assertNotContains(home, 'href="/kalender.ics?')
        for kind in ("template", "minutes", "committee", "unknown"):
            with self.subTest(kind=kind):
                response = self.client.get("/", {"art": kind, "q": "Haushalt"}, **host)
                self.assertNotContains(response, 'href="/kalender.ics')

        for kind in ("", "meeting"):
            with self.subTest(kind=kind):
                filters = {"q": "Haushalt", "organisation": str(self.org), "gremium": str(self.committee),
                           "von": "2026-10-08", "bis": "2026-10-09"}
                if kind:
                    filters["art"] = kind
                response = self.client.get("/", {**filters, "page": 2}, **host)
                self.assertContains(response, "Passende Sitzungstermine als Kalenderdatei (ICS)", count=1)
                links = re.findall(r'href="(/kalender\.ics\?[^"]*)"', response.content.decode())
                self.assertEqual(len(links), 1)
                link = unescape(links[0])
                self.assertEqual(parse_qs(urlsplit(link).query), {key: [value] for key, value in filters.items()})
                self.assertContains(self.client.get(link, **host), "DTSTART:20261008T160000Z")

    @override_settings(ROOT_URLCONF=__name__, SERVER_ROLE="public",
                       ALLOWED_HOSTS=["rat.example.org", "fremd.example.org"])
    def test_calendar_month_groups_local_days_and_keeps_scope(self):
        other = uuid.uuid4()
        foreign = uuid.uuid4()
        PortalConfiguration.objects.create(
            organization_id=self.org, domains=["rat.example.org"], organizations=[str(self.org), str(other)],
        )
        PortalConfiguration.objects.create(
            organization_id=foreign, domains=["fremd.example.org"], organizations=[str(foreign)],
        )
        for org, label in ((self.org, "Rat A"), (other, "Rat B"), (foreign, "Fremder Rat")):
            PublicRecord.objects.create(id=org, organization_id=org, kind="organization", title=label, body="")

        def meeting(number, start, *, org=None, kind="meeting", end="2026-11-03T08:30:00Z"):
            return PublicRecord.objects.create(
                id=uuid.UUID(int=number), organization_id=org or self.org, kind=kind,
                title=f"Sitzung {number:02}", body="",
                metadata={"starts_at": start, "ends_at": end, "location": "Saal <Nord>"},
            )
        # 31 October UTC, but already 1 November in Berlin. The equal instants differ in spelling.
        first = meeting(11, "2026-10-31T23:15:00Z")
        tied = meeting(12, "2026-11-01T00:15:00+01:00")
        next_day = meeting(13, "2026-11-02T18:00:00+01:00", org=other)
        foreign_record = meeting(14, "2026-11-02T18:00:00+01:00", org=foreign)
        legacy = meeting(15, "2026-11-02T18:00:00")
        other_kind = meeting(16, "2026-11-02T18:00:00+01:00", kind="template")
        reversed_time = meeting(17, "2026-11-02T18:00:00+01:00", end="2026-11-01T00:00:00Z")
        withdrawn = meeting(18, "2026-11-01T00:45:00+01:00")
        withdrawn_id = withdrawn.pk
        withdrawn.delete()

        with patch("core.public_portal.timezone.now", return_value=datetime(2026, 10, 31, 23, 30, tzinfo=UTC)):
            nov = self.client.get("/kalender/", HTTP_HOST="rat.example.org")
            filtered = self.client.get("/kalender/", {"monat": "2026-11", "organisation": str(self.org)},
                                       HTTP_HOST="rat.example.org")
            foreign_only = self.client.get("/kalender/", {"monat": "2026-11"}, HTTP_HOST="fremd.example.org")
        self.assertEqual(nov.context["month_input"], "2026-11")
        self.assertEqual([[p.pk for p in g["records"]] for g in nov.context["groups"]],
                         [[first.pk, tied.pk], [next_day.pk]])
        self.assertContains(nov, '<h2 id="public-day-2026-11-01" tabindex="-1">')
        self.assertContains(nov, f'href="/informationen/{first.pk}/?kalendermonat=2026-11"')
        for record, day in ((first, "2026-11-01"), (tied, "2026-11-01"), (next_day, "2026-11-02")):
            self.assertContains(nov, f'aria-labelledby="public-calendar-link-{record.pk} public-day-{day} public-meeting-context-{record.pk}"', count=1)
            self.assertContains(nov, f'id="public-calendar-link-{record.pk}"', count=1)
            self.assertContains(nov, f'<span id="public-meeting-context-{record.pk}"><time', count=1)
        self.assertContains(nov, "Saal &lt;Nord&gt;")
        self.assertContains(nov, "Veröffentlicht")
        for record in (foreign_record, legacy, other_kind, reversed_time):
            self.assertNotContains(nov, record.title)
        self.assertNotContains(nov, "Fremder Rat")
        self.assertNotContains(nov, str(withdrawn_id))
        self.assertNotContains(nov, self.record.title)
        self.assertNotContains(filtered, next_day.title)
        self.assertContains(filtered, f'monat=2026-12&amp;organisation={self.org}')
        self.assertContains(filtered, f'monat=2026-10&amp;organisation={self.org}')
        self.assertContains(filtered, f'monat=2026-11&amp;organisation={self.org}')
        self.assertContains(filtered, f'value="{self.org}" selected')
        self.assertContains(foreign_only, foreign_record.title)
        self.assertNotContains(foreign_only, first.title)
        self.assertEqual(self.client.get(f"/informationen/{foreign_record.pk}/", HTTP_HOST="rat.example.org").status_code, 404)
        for value in (str(foreign), "invalid"):
            forbidden = self.client.get("/kalender/", {"monat": "2026-11", "organisation": value},
                                        HTTP_HOST="rat.example.org")
            self.assertContains(forbidden, "Die Körperschaft ist hier nicht verfügbar.")
            self.assertNotContains(forbidden, first.title)

    @override_settings(ROOT_URLCONF=__name__, SERVER_ROLE="public")
    def test_calendar_month_empty_invalid_and_year_navigation(self):
        empty = self.client.get("/kalender/", {"monat": "2026-12"})
        self.assertContains(empty, "keine Sitzungstermine veröffentlicht.")
        self.assertContains(empty, "monat=2027-01")
        invalid = self.client.get("/kalender/", {"monat": "2026-13"})
        self.assertContains(invalid, "Der gewählte Monat ist ungültig.")
        self.assertNotContains(invalid, self.record.title)
        self.assertContains(self.client.get("/"), 'href="/kalender/"')
        self.assertEqual(self.client.get("/kalender.ics").headers["Content-Type"], "text/calendar; charset=utf-8")

    @override_settings(ROOT_URLCONF=__name__, SERVER_ROLE="public")
    def test_calendar_reports_each_invalid_filter_combination(self):
        for invalid_month in (False, True):
            for unavailable in (False, True):
                with self.subTest(invalid_month=invalid_month, unavailable=unavailable):
                    params = {"monat": "2026-13" if invalid_month else "2026-10"}
                    if unavailable:
                        params["organisation"] = "invalid"
                    response = self.client.get("/kalender/", params)
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.context["invalid_month"], invalid_month)
                    self.assertEqual(response.context["unavailable"], unavailable)
                    for text, expected in (
                        ("Der gewählte Monat ist ungültig.", invalid_month),
                        ("Die Körperschaft ist hier nicht verfügbar.", unavailable),
                        ("Bitte wählen Sie neu.", invalid_month or unavailable),
                    ):
                        if expected:
                            self.assertContains(response, text, count=1)
                        else:
                            self.assertNotContains(response, text)
                    if invalid_month and unavailable:
                        self.assertContains(
                            response,
                            "Der gewählte Monat ist ungültig. Die Körperschaft ist hier nicht verfügbar. Bitte wählen Sie neu.",
                        )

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
        self.assertContains(response, 'action="#public-results-heading"')
        self.assertContains(response, 'href="/#public-search-heading">Alle Filter zurücksetzen')
        page_links = re.findall(r'href="([^"]*)" aria-label="Vorherige Ergebnisseite"', response.content.decode())
        self.assertEqual(len(page_links), 1)
        previous = urlsplit(unescape(page_links[0]))
        self.assertEqual(previous.fragment, "public-results-heading")
        self.assertEqual(parse_qs(previous.query), {**{k: [str(v)] for k, v in params.items()}, "page": ["1"]})
        chip_links = re.findall(r'href="([^"]*)" aria-label="Filter [^"]* entfernen"', response.content.decode())
        self.assertEqual(len(chip_links), len(params) - 1)
        for chip_link in chip_links:
            self.assertEqual(urlsplit(unescape(chip_link)).fragment, "public-results-heading")
        self.assertNotContains(response, foreign.title)
        self.assertContains(response, "Filter Gremium: Muster-Ausschuss entfernen")
        self.assertContains(response, "Filter Sitzungsdatum von: 08.10.2026 entfernen")
        result = response.context["page"][0]
        links = re.findall(rf'href="(/informationen/{result.pk}/[^"]*)"', response.content.decode())
        self.assertEqual(len(links), 1)
        self.assertEqual(set(parse_qs(urlsplit(unescape(links[0])).query)), {"zur_suche"})
        opened = self.client.get(unescape(links[0]), **host)
        self.assertContains(opened, "Zurück zu den Suchergebnissen")
        return_path = opened.context["search_return_url"]
        self.assertEqual(urlsplit(return_path).path, "/")
        self.assertEqual(urlsplit(return_path).fragment, "public-search-return")
        self.assertEqual(parse_qs(urlsplit(return_path).query),
                         {**{key: [str(value)] for key, value in params.items()}, "zum_treffer": [str(result.pk)]})
        returned = self.client.get(return_path, **host)
        self.assertContains(returned, "Seite 2 von 2")
        self.assertContains(returned, 'id="public-results-heading" tabindex="-1" aria-describedby="public-result-count"')
        self.assertNotContains(returned, foreign.title)
        self.assertContains(returned, f'id="public-search-return" href="/informationen/{result.pk}/')
        self.assertContains(returned, 'id="public-search-return"', count=1)
        self.assertNotContains(returned, "zum_treffer=")
        # A foreign, removed, filtered-out, or duplicated target never changes the results.
        for hint in (str(foreign.pk), str(uuid.uuid4()), [str(result.pk), str(result.pk)]):
            fallback = self.client.get("/", {**params, "zum_treffer": hint}, **host)
            self.assertContains(fallback, '<span id="public-search-return" tabindex="-1">Veröffentlichte Informationen</span>')
            self.assertContains(fallback, "22 Treffer")
            self.assertNotContains(fallback, foreign.title)
            self.assertNotContains(fallback, "zum_treffer=")
        moved = self.client.get("/", {**params, "page": 1, "zum_treffer": str(result.pk)}, **host)
        self.assertContains(moved, '<span id="public-search-return" tabindex="-1">Veröffentlichte Informationen</span>')
        self.assertEqual(
            self.client.get(f"/informationen/{foreign.pk}/", {"zur_suche": urlencode(params)}, **host).status_code, 404
        )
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
        withdrawn_detail = self.client.get(f"/informationen/{withdrawn_id}/", {"zur_suche": urlencode(params)}, **host)
        withdrawn_return = withdrawn_detail.context["search_return_url"]
        self.record.delete()
        self.assertContains(self.client.get("/" + without_committee, **host), "21 Treffer")
        self.assertEqual(self.client.get(f"/informationen/{withdrawn_id}/", **host).status_code, 404)
        missing = self.client.get(withdrawn_return, **host)
        self.assertContains(missing, '<span id="public-search-return" tabindex="-1">Veröffentlichte Informationen</span>')
        self.assertContains(missing, "21 Treffer")

    @override_settings(ROOT_URLCONF=__name__, SERVER_ROLE="public")
    def test_primary_search_keeps_query_and_invalid_filter_visible(self):
        response = self.client.get("/", {"q": "<Kein-Treffer>", "art": "minutes"})
        self.assertContains(response, '<details class="bm-public-more-filters">')
        self.assertContains(response, "0 Treffer")
        self.assertContains(response, "&lt;Kein-Treffer&gt;")
        self.assertNotContains(response, "<Kein-Treffer>")
        self.assertContains(response, "Keine passenden Veröffentlichungen")
        self.assertContains(response, 'href="#public-search-heading">Suchbegriff oder Filter ändern')
        self.assertContains(response, 'class="bm-public-filter-actions bm-public-empty-actions" aria-label="Suche korrigieren"', count=1)
        self.assertContains(response, 'href="/#public-results-heading">Alle Veröffentlichungen anzeigen</a>', count=1)
        self.assertContains(response, 'id="public-search-heading" tabindex="-1"')
        self.assertContains(response, 'id="public-result-count">0 Treffer')
        self.assertNotContains(response, "Seite 1 von 1")
        incompatible = self.client.get("/", {"q": "Haushalt", "art": "minutes", "von": "2026-02-31"})
        self.assertContains(incompatible, "Filter Sitzungsdatum von: Ungültiges Datum entfernen")
        self.assertContains(incompatible, "Für diese Dokumentart entfernen Sie Gremium und Sitzungsdatum")
        self.assertContains(incompatible, 'aria-describedby="public-result-count public-invalid-date-help public-result-filter-help"')
        self.assertContains(incompatible, 'id="public-result-filter-help"')
        self.assertContains(incompatible, 'value="Haushalt"')
        self.assertContains(incompatible, '<option value="minutes" selected>Niederschriften</option>', html=True)

    @override_settings(ROOT_URLCONF=__name__, SERVER_ROLE="public", ALLOWED_HOSTS=["rat.example.org"])
    def test_incompatible_meeting_filters_are_reset_without_clearing_search_or_scope(self):
        PortalConfiguration.objects.create(organization_id=self.org, domains=["rat.example.org"],
                                           organizations=[str(self.org)])
        PublicRecord.objects.create(id=self.org, organization_id=self.org, kind="organization",
                                    title="Musterverwaltung")
        PublicRecord.objects.create(id=uuid.uuid4(), organization_id=self.org, kind="minutes",
                                    title="Musterprotokoll", body="Neuer Haushalt und Beratung")
        PublicRecord.objects.create(id=uuid.uuid4(), organization_id=uuid.uuid4(), kind="minutes",
                                    title="Fremdes Protokoll", body="Haushalt und Beratung")
        host = {"HTTP_HOST": "rat.example.org"}
        params = dict(q=" Haushalt ", art="minutes", organisation=str(self.org),
                      gremium=str(self.committee), von="2026-02-31", bis="2026-12-01",
                      page=2, ignored="https://example.invalid/")
        response = self.client.get("/", params, **host)
        self.assertContains(response, "0 Treffer")
        link = re.search(r'href="([^"]*)"[^>]*>Sitzungsfilter entfernen</a>', response.content.decode())
        self.assertIsNotNone(link)
        href = unescape(link[1])
        location = urlsplit(href)
        self.assertEqual(location.path, "/")
        self.assertEqual(location.fragment, "public-results-heading")
        self.assertEqual(parse_qs(location.query), {"q": ["Haushalt"], "art": ["minutes"],
                                                    "organisation": [str(self.org)]})
        fixed = self.client.get(href, **host)
        self.assertContains(fixed, "1 Treffer")
        self.assertContains(fixed, "Musterprotokoll")
        self.assertNotContains(fixed, "Fremdes Protokoll")
        self.assertNotContains(fixed, "Sitzungsfilter entfernen</a>")
        unavailable = self.client.get("/", {**params, "organisation": "ungültige Auswahl"}, **host)
        link = re.search(r'href="([^"]*)"[^>]*>Sitzungsfilter entfernen</a>', unavailable.content.decode())
        self.assertContains(self.client.get(unescape(link[1]), **host), "0 Treffer")

    @override_settings(ROOT_URLCONF=__name__, SERVER_ROLE="public")
    def test_invalid_calendar_dates_link_to_first_affected_field(self):
        for bad, first in (
            ({"von": "2026-02-31", "bis": "2026-12-01"}, "from"),
            ({"bis": "not-a-date", "von": "2026-01-01"}, "to"),
            ({"bis": "2026-00-01", "von": "bad"}, "from"),
        ):
            with self.subTest(bad=bad):
                response = self.client.get("/", {"q": "Haushalt", "art": "meeting", **bad})
                self.assertContains(response, 'aria-describedby="public-result-count public-invalid-date-help"')
                self.assertContains(response, 'id="public-invalid-date-help"')
                self.assertContains(response, f'href="#public-{first}">Sitzungsdatum korrigieren')
                self.assertContains(response, 'aria-invalid="true"', count=2 if bad["von"] == "bad" else 1)
                self.assertContains(response, 'value="Haushalt"')
                self.assertContains(response, "0 Treffer")
                self.assertNotContains(response, 'id="public-date-order-help"')

        corrected = self.client.get("/", {"q": "Haushalt", "art": "meeting",
                                         "von": "2026-10-08", "bis": "2026-10-09"})
        self.assertNotContains(corrected, "public-invalid-date-help")
        self.assertContains(corrected, self.record.title)

    @override_settings(ROOT_URLCONF=__name__, SERVER_ROLE="public")
    def test_return_context_is_route_bound_and_never_used_as_detail_filter(self):
        path = f"/informationen/{self.record.pk}/"
        direct = self.client.get(path)
        self.assertContains(direct, "Zur Bürgerinformation")
        self.assertNotContains(direct, "Zurück zu den Suchergebnissen")
        self.assertEqual(direct.context["search_return_url"], "")
        empty_return = self.client.get(path, {"zur_suche": ""})
        self.assertEqual(empty_return.context["search_return_url"], f"/?zum_treffer={self.record.pk}#public-search-return")
        unrelated = self.client.get(path, {"zur_suche": urlencode({
            "q":"anderes Thema", "art":"minutes", "page":"0002", "next":"https://elsewhere.invalid/",
            "organisation":"unbrauchbar", "von":"2026-02-31",
        })})
        self.assertContains(unrelated, self.record.title)
        self.assertEqual(unrelated.context["search_return_url"],
                         f"/?q=anderes+Thema&art=minutes&page=2&zum_treffer={self.record.pk}#public-search-return")
        self.assertNotContains(unrelated, "elsewhere.invalid")
        for raw in ("https://elsewhere.invalid/", "x=1&" * 8, "q=" + "a" * 4000):
            with self.subTest(raw_length=len(raw)):
                result = self.client.get(path, {"zur_suche": raw})
                self.assertEqual(result.status_code, 200)
                self.assertIn(result.context["search_return_url"], ("", f"/?zum_treffer={self.record.pk}#public-search-return"))

    @override_settings(ROOT_URLCONF=__name__, SERVER_ROLE="public",
                       ALLOWED_HOSTS=["rat.example.org", "fremd.example.org"])
    def test_calendar_return_retains_selected_month_and_organization(self):
        other = uuid.uuid4()
        for host, org in (("rat.example.org", self.org), ("fremd.example.org", other)):
            PortalConfiguration.objects.create(organization_id=org, domains=[host], organizations=[str(org)])
            PublicRecord.objects.create(id=org, organization_id=org, kind="organization",
                                        title=f"Körperschaft {host}", body="", metadata={})
        original = {"monat": "2026-10", "organisation": str(self.org)}
        host = {"HTTP_HOST": "rat.example.org"}
        calendar = self.client.get("/kalender/", original, **host)
        path = f"/informationen/{self.record.pk}/"
        link = unescape(re.search(r'href="(' + re.escape(path) + r'[^"]*)"', calendar.content.decode())[1])
        self.assertEqual(parse_qs(urlsplit(link).query),
                         {"kalendermonat": ["2026-10"], "kalenderorganisation": [str(self.org)]})
        detail_page = self.client.get(link, **host)
        self.assertContains(detail_page, "Zurück zum Sitzungskalender")
        back = detail_page.context["calendar_return_url"]
        self.assertEqual(back, "/kalender/?" + urlencode(original) + "#public-day-2026-10-08")
        returned = self.client.get(back.split("#")[0], **host)
        self.assertContains(returned, self.record.title)
        self.assertContains(returned, f'value="{self.org}" selected')
        self.assertEqual(self.client.get(link, HTTP_HOST="fremd.example.org").status_code, 404)
        for params in ({"kalendermonat": "2026-13"},
                       {"kalendermonat": "2026-10", "kalenderorganisation": str(other)}):
            invalid = self.client.get(path, params, **host)
            self.assertContains(invalid, self.record.title)
            self.assertEqual(invalid.context["calendar_return_url"], "")
            self.assertContains(invalid, "Zur Bürgerinformation")
        from_search = self.client.get(link + "&zur_suche=q%3DTest", **host)
        self.assertContains(from_search, "Zurück zu den Suchergebnissen")
        self.assertContains(from_search, f'href="/?q=Test&amp;zum_treffer={self.record.pk}#public-search-return"')

    @override_settings(ROOT_URLCONF=__name__, SERVER_ROLE="public", ALLOWED_HOSTS=["rat.example.org"])
    def test_return_preserves_recognized_dates_from_shared_search(self):
        PortalConfiguration.objects.create(organization_id=self.org, domains=["rat.example.org"],
                                           organizations=[str(self.org)])
        host = {"HTTP_HOST": "rat.example.org"}
        PublicRecord.objects.create(id=uuid.uuid4(), organization_id=self.org, kind="meeting",
                                    title="Sitzung am Folgetag", metadata={
                                        **self.record.metadata, "starts_at": "2026-10-09T18:00:00+02:00",
                                    })
        for raw in ("20261008", "2026-10-8", "2026-10-08", "2026-W41-4"):
            date_args = {"von": raw, "bis": raw}
            with self.subTest(date_args=date_args):
                response = self.client.get("/", {"art": "meeting", **date_args}, **host)
                self.assertEqual(list(response.context["page"].object_list), [self.record])
                href = re.search(r'href="([^"]*zur_suche=[^"]*)"', response.content.decode()).group(1)
                detail_response = self.client.get(unescape(href), **host)
                back_links = re.findall(r'href="([^"]*#public-search-return)"', detail_response.content.decode())
                self.assertEqual(len(back_links), 1)
                back = unescape(back_links[0])
                self.assertEqual(parse_qs(urlsplit(back).query)["von"], ["2026-10-08"])
                self.assertEqual(parse_qs(urlsplit(back).query)["bis"], ["2026-10-08"])
                result = self.client.get(back, **host)
                self.assertEqual(list(result.context["page"].object_list), [self.record])

    @override_settings(ROOT_URLCONF=__name__, SERVER_ROLE="public", ALLOWED_HOSTS=["rat.example.org"])
    def test_calendar_export_cap_counts_emittable_meetings(self):
        PortalConfiguration.objects.create(organization_id=self.org, domains=["rat.example.org"],
                                           organizations=[str(self.org)])
        malformed = [
            PublicRecord(id=uuid.uuid4(), organization_id=self.org, kind="meeting", title=f"Historischer Testeintrag {i}",
                         metadata={"starts_at": "2025-01-01T10:00:00", "ends_at": "2025-01-01T11:00:00"})
            for i in range(1000)
        ]
        PublicRecord.objects.bulk_create(malformed)
        host = {"HTTP_HOST": "rat.example.org"}
        may_see = self.client.get(f"/informationen/{self.record.pk}/", **host)
        self.assertContains(may_see, self.record.title)
        export = self.client.get("/kalender.ics", **host)
        self.assertContains(export, f"UID:{self.record.pk}", count=1)
        self.assertNotContains(export, "Historischer Testeintrag")

    @override_settings(ROOT_URLCONF=__name__, SERVER_ROLE="public", ALLOWED_HOSTS=["rat.example.org"])
    def test_calendar_export_keeps_event_cap_order_and_projection_scope(self):
        PortalConfiguration.objects.create(
            organization_id=self.org, domains=["rat.example.org"], organizations=[str(self.org)],
        )
        meetings = [
            PublicRecord(id=uuid.uuid4(), organization_id=self.org, kind="meeting",
                         title=f"Agenda {i:04d} Testexport",
                         metadata={"starts_at": "2025-01-02T10:00:00Z", "ends_at": "2025-01-02T11:00:00Z",
                                   "committee_id": str(self.committee)})
            for i in range(1001)
        ]
        PublicRecord.objects.bulk_create(meetings)
        for i, org, kind, committee in (
            (1, uuid.uuid4(), "meeting", self.committee),
            (2, self.org, "template", self.committee),
            (3, self.org, "meeting", uuid.uuid4()),
        ):
            PublicRecord.objects.create(
                id=uuid.uuid4(), organization_id=org, kind=kind, title=f"Excluded {i} Testexport",
                metadata={"starts_at": "2025-01-01T10:00:00Z", "ends_at": "2025-01-01T11:00:00Z",
                          "committee_id": str(committee)},
            )
        withdrawn = PublicRecord.objects.create(
            id=uuid.uuid4(), organization_id=self.org, kind="meeting", title="Withdrawn Testexport",
            metadata={"starts_at": "2025-01-01T10:00:00Z", "ends_at": "2025-01-01T11:00:00Z",
                      "committee_id": str(self.committee)},
        )
        withdrawn.delete()

        export = self.client.get("/kalender.ics", {"q": "Testexport", "gremium": str(self.committee)},
                                 HTTP_HOST="rat.example.org")
        self.assertEqual(export.status_code, 200)
        uids = re.findall(r"^UID:([^\r\n]+)", export.content.decode(), re.MULTILINE)
        self.assertEqual(uids, [f"{record.pk}@beschlussmanufaktur" for record in meetings[:1000]])

    @override_settings(ROOT_URLCONF=__name__, SERVER_ROLE="public", ALLOWED_HOSTS=["rat.example.org"])
    @patch("core.public_portal._ICS_CANDIDATE_LIMIT", 3)
    def test_calendar_export_bounds_invalid_candidate_scan(self):
        PortalConfiguration.objects.create(
            organization_id=self.org, domains=["rat.example.org"], organizations=[str(self.org)],
        )
        for day in (1, 2, 3):
            PublicRecord.objects.create(
                id=uuid.uuid4(), organization_id=self.org, kind="meeting", title=f"Legacy {day}",
                metadata={"starts_at": f"2025-01-0{day}T10:00:00", "ends_at": "2025-01-04T11:00:00Z"},
            )
        export = self.client.get("/kalender.ics", HTTP_HOST="rat.example.org")
        self.assertContains(export, "END:VCALENDAR")
        self.assertNotContains(export, "BEGIN:VEVENT")
