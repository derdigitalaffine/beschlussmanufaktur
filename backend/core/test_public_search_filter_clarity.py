from datetime import timedelta
from html.parser import HTMLParser
from uuid import uuid4

from django.test import TestCase, override_settings
from django.urls import path
from django.utils import timezone

from .models import PortalConfiguration, PublicRecord
from .public_portal import calendar_feed, calendar_month, detail, index

urlpatterns = [
    path("", index, name="home"),
    path("informationen/<uuid:record_id>/", detail, name="public_detail"),
    path("kalender.ics", calendar_feed, name="public_calendar"),
    path("kalender/", calendar_month, name="public_calendar_month"),
]


class FilterMarkup(HTMLParser):
    def __init__(self, response):
        super().__init__()
        self.selects = {}
        self.options = {}
        self._selected = None
        self._current_option = None
        self.feed(response.content.decode())

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "select":
            self._selected = attrs.get("id")
            self.selects[self._selected] = attrs
            self.options[self._selected] = {}
        elif tag == "option" and self._selected:
            self._current_option = attrs.get("value")
            self.options[self._selected][self._current_option] = ""

    def handle_data(self, data):
        if self._selected and self._current_option is not None:
            self.options[self._selected][self._current_option] += data

    def handle_endtag(self, tag):
        if tag == "option":
            self._current_option = None
        elif tag == "select":
            self._selected = None


@override_settings(ROOT_URLCONF=__name__, SERVER_ROLE="public", ALLOWED_HOSTS=["rat.example.org"])
class PublicSearchFilterClarityTests(TestCase):
    def setUp(self):
        self.org, self.other, self.no_title, self.foreign = (uuid4() for _ in range(4))
        PortalConfiguration.objects.create(
            organization_id=self.org, domains=["rat.example.org"],
            organizations=[str(self.org), str(self.other), str(self.no_title)],
        )
        self.publish(self.org, "organization", "Fiktive Gemeinde Nord", self.org)
        self.publish(self.other, "organization", "Fiktive Gemeinde Süd & Tal", self.other)
        self.publish(self.foreign, "organization", "Nicht öffentlich auf diesem Host", self.foreign)
        self.c1 = self.publish(self.org, "committee", "Bauausschuss")
        self.c2 = self.publish(self.other, "committee", "Bauausschuss")
        self.c3 = self.publish(self.no_title, "committee", "Bauausschuss")
        self.c4 = self.publish(self.org, "committee", "Einziges Gremium")
        self.foreign_committee = self.publish(self.foreign, "committee", "Fremder Ausschuss")

    def publish(self, org, kind, title, pk=None, **extra):
        return PublicRecord.objects.create(id=pk or uuid4(), organization_id=org,
                                           kind=kind, title=title, **extra)

    def get(self, **params):
        response = self.client.get("/", params, HTTP_HOST="rat.example.org")
        self.assertEqual(response.status_code, 200)
        return response

    def test_duplicate_committee_titles_use_same_scoped_option_and_chip_label(self):
        labels = {
            str(self.c1.pk): "Bauausschuss · Fiktive Gemeinde Nord",
            str(self.c2.pk): "Bauausschuss · Fiktive Gemeinde Süd & Tal",
            str(self.c3.pk): "Bauausschuss",
            str(self.c4.pk): "Einziges Gremium",
        }
        for item in (self.c1, self.c2, self.c3, self.c4):
            with self.subTest(committee=item.pk):
                response = self.get(gremium=str(item.pk))
                markup = FilterMarkup(response)
                self.assertEqual(markup.options["public-gremium"], {"": "Alle Gremien", **labels})
                self.assertEqual(response.context["active_filters"][0]["value"], labels[str(item.pk)])
                self.assertNotIn("aria-invalid", markup.selects["public-gremium"])
                self.assertNotContains(response, "Nicht öffentlich auf diesem Host")
                self.assertNotContains(response, self.foreign_committee.title)

    def test_unavailable_selects_have_independent_field_specific_corrections(self):
        response = self.get(art="unbekannt", organisation=str(self.foreign),
                            gremium=str(self.foreign_committee.pk))
        self.assertContains(response, "0 Treffer")
        markup = FilterMarkup(response)
        for field, help_id in (("public-kind", "public-kind-correction"),
                               ("public-organisation", "public-organization-correction"),
                               ("public-gremium", "public-committee-correction")):
            value = markup.selects[field]
            self.assertEqual(value["aria-invalid"], "true")
            self.assertIn(help_id, value["aria-describedby"].split())
            self.assertContains(response, f'id="{help_id}"', count=1)
        self.assertContains(response, "Filter Gremium: Auswahl nicht verfügbar entfernen")
        self.assertContains(response, "Filter Körperschaft: Auswahl nicht verfügbar entfernen")
        self.assertContains(response, "Filter Dokumentart: Unbekannte Dokumentart entfernen")
        self.assertNotContains(response, self.foreign_committee.title)
        self.assertNotContains(response, "Nicht öffentlich auf diesem Host")
        # A document kind available through a direct URL remains valid even
        # though the initial abbreviated dropdown lists just three kinds.
        for kind in ("meeting", "template", "minutes", "committee", "organization", "person"):
            valid = self.get(art=kind, organisation=str(self.org), gremium=str(self.c1.pk))
            fields = FilterMarkup(valid).selects
            for field in ("public-kind", "public-organisation", "public-gremium"):
                self.assertNotIn("aria-invalid", fields[field])
            self.assertNotContains(valid, 'id="public-kind-correction"')

    def test_whitespace_search_is_same_as_empty_start_without_other_filters(self):
        start = timezone.now() + timedelta(days=7)
        meeting = self.publish(self.org, "meeting", "Kommende Test-Sitzung", metadata={
            "starts_at": start.isoformat(), "ends_at": (start + timedelta(hours=1)).isoformat(),
            "location": "Testsaal", "committee_id": str(self.c1.pk),
        })
        empty = self.get()
        for term in ("", "   ", " \t\n "):
            response = self.get(q=term)
            self.assertTrue(response.context["show_upcoming"])
            self.assertEqual([x.pk for x in response.context["upcoming_meetings"]], [meeting.pk])
            self.assertEqual(response.context["page"].paginator.count, empty.context["page"].paginator.count)
            self.assertContains(response, 'id="public-upcoming-heading"')
            self.assertNotContains(response, "Filter Suchbegriff:")
        for params in ({"q": meeting.title}, {"q": " ", "art": "meeting"},
                       {"q": " ", "page": 2}, {"q": " ", "organisation": str(self.org)}):
            response = self.get(**params)
            self.assertFalse(response.context["show_upcoming"])
            self.assertNotContains(response, 'id="public-upcoming-heading"')
