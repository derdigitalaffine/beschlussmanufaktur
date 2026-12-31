from datetime import timedelta
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import Meeting, Membership, Organization, RegistryRecord
from .test_meetings import MeetingFixture


class Links(HTMLParser):
    def __init__(self, response):
        super().__init__()
        self.links = []
        self.feed(response.content.decode())

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.links.append(dict(attrs))


@override_settings(SERVER_ROLE="internal")
class MeetingListPaginationTests(MeetingFixture, TestCase):
    def setUp(self):
        super().setUp()
        now = timezone.now()
        self.meeting.title = "Bürger & Rat – noch nicht freigegebene Vorbereitung"
        self.meeting.save(update_fields=["title"])
        self.meetings = Meeting.objects.bulk_create([
            Meeting(
                organization=self.org, committee=self.committee, chair=self.chair,
                scribe=self.clerk, created_by=self.clerk, state="finished",
                title=f"Bürger & Rat – Archiv {i:02}", location="Rathaus",
                starts_at=now - timedelta(days=1 + i // 3),
                ends_at=now - timedelta(days=1 + i // 3) + timedelta(hours=1),
            ) for i in range(57)
        ])
        self.next = Meeting.objects.create(
            organization=self.org, committee=self.committee, chair=self.chair,
            scribe=self.clerk, created_by=self.clerk, state="invited",
            title="Nächster Testtermin", location="Rathaus",
            starts_at=now + timedelta(days=2), ends_at=now + timedelta(days=2, hours=1),
        )
        other = Organization.objects.create(name="Fiktive fremde Körperschaft", kind="municipality")
        committee = RegistryRecord.objects.create(organization=other, kind="committee", name="Fremdrat")
        Membership.objects.create(organization=other, user=self.clerk, role="clerk")
        Membership.objects.create(organization=other, user=self.chair, role="chair")
        self.foreign = Meeting.objects.create(
            organization=other, committee=committee, chair=self.chair,
            scribe=self.clerk, created_by=self.clerk, state="finished",
            title="Bürger & Rat – Fremdtermin", location="Rathaus",
            starts_at=now - timedelta(days=1), ends_at=now - timedelta(days=1) + timedelta(hours=1),
        )
        self.client.force_login(self.member)
        session = self.client.session
        session["context_id"] = str(self.m.pk)
        session.save()
        self.route = reverse("meetings")
        self.filters = {"q": "Bürger & Rat", "state": "finished"}

    def fetch(self, **params):
        response = self.client.get(self.route, {**self.filters, **params})
        self.assertEqual(response.status_code, 200)
        return response

    def test_complete_ordered_results_across_bounded_pages_and_return(self):
        expected_ids = [obj.pk for obj in sorted(
            self.meetings, key=lambda x: (-x.starts_at.timestamp(), x.pk)
        )]
        actual_ids = []
        for number, size, label in ((1, 25, "Termine 1–25 von 57"),
                                    (2, 25, "Termine 26–50 von 57"),
                                    (3, 7, "Termine 51–57 von 57")):
            response = self.fetch(page=number)
            rows = response.context["meetings"]
            self.assertEqual(len(rows), size)
            actual_ids.extend(row.pk for row in rows)
            self.assertContains(response, label)
            self.assertContains(response, f"Seite {number} von 3")
            self.assertContains(response, self.next.title)
            self.assertContains(response, "58</strong><span>Zugängliche Sitzungen")
            self.assertNotContains(response, self.meeting.title)
            self.assertNotContains(response, self.foreign.title)
            self.assertNotContains(response, "Neue Sitzung planen")
            links = Links(response).links
            pagination = [a for a in links if a.get("rel") in ("prev", "next")]
            self.assertEqual({a["rel"] for a in pagination},
                             ({"prev"} if number > 1 else set()) |
                             ({"next"} if number < 3 else set()))
            for link in pagination:
                target = urlsplit(link["href"])
                self.assertEqual(target.path, self.route)
                self.assertEqual(target.fragment, "meetings-title")
                self.assertEqual(parse_qs(target.query), {
                    "q": ["Bürger & Rat"], "state": ["finished"],
                    "page": [str(number + (1 if link["rel"] == "next" else -1))],
                })
            if number == 2:
                detail = reverse("meeting_detail", args=[rows[0].pk])
                link = next(a["href"] for a in links if urlsplit(a.get("href", "")).path == detail)
                self.assertEqual(parse_qs(urlsplit(link).query), {
                    "from_list": ["1"], "q": ["Bürger & Rat"], "state": ["finished"], "page": ["2"],
                })
                opened = self.client.get(link)
                self.assertEqual(opened.status_code, 200)
                back = opened.context["calendar_url"]
                self.assertEqual(urlsplit(back).fragment, "meetings-title")
                returned = self.client.get(back)
                self.assertEqual([x.pk for x in returned.context["meetings"]], [x.pk for x in rows])
        self.assertEqual(actual_ids, expected_ids)

    def test_changed_filters_and_invalid_or_stale_pages(self):
        for value in ("0", "-2", "abc", "１２", "1234567"):
            with self.subTest(value=value):
                response = self.fetch(page=value, next="https://example.invalid/")
                self.assertEqual(response.context["page"].number, 1)
                self.assertNotContains(response, "example.invalid")
        self.assertEqual(self.fetch(page="999999").context["page"].number, 3)
        empty = self.fetch(page=3, q="Nicht vorhanden")
        self.assertContains(empty, "0 Termine angezeigt")
        self.assertNotContains(empty, 'aria-label="Seiten der Sitzungsliste"')
        self.assertEqual(empty.context["page"].number, 1)
        # New submission has no page parameter; reset remains the canonical
        # first page, while an unfiltered page 2 retains its own return link.
        unfiltered = self.client.get(self.route, {"page": 2})
        self.assertEqual(unfiltered.context["page"].number, 2)
        row = unfiltered.context["meetings"][0]
        detail = reverse("meeting_detail", args=[row.pk])
        href = next(a["href"] for a in Links(unfiltered).links
                    if urlsplit(a.get("href", "")).path == detail)
        self.assertEqual(parse_qs(urlsplit(href).query), {"from_list": ["1"], "page": ["2"]})
        opened = self.client.get(href)
        self.assertEqual(opened.context["calendar_url"], self.route + "?page=2#meetings-title")
        self.assertFalse(opened.context["calendar_filtered"])
        self.assertEqual(self.client.get(detail, {"page": 2}).context["calendar_url"], self.route)
        self.assertEqual(self.client.get(self.route).context["page"].number, 1)
