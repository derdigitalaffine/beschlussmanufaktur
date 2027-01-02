from datetime import timedelta
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format

from .models import Invitation, Membership, Organization, User


class Links(HTMLParser):
    def __init__(self, response):
        super().__init__()
        self.entries = []
        self.feed(response.content.decode())

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.entries.append(dict(attrs))


class UsersHistoryUITests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Fiktive Gemeinde", kind="municipality")
        self.other = Organization.objects.create(name="Fiktive andere Gemeinde", kind="municipality")
        self.admin = User.objects.create_user(username="history-admin", email="admin-history@example.invalid")
        self.context = Membership.objects.create(
            user=self.admin, organization=self.org, role="organization_admin"
        )
        self.client.force_login(self.admin)
        session = self.client.session
        session["context_id"] = str(self.context.pk)
        session.save()
        self.route = reverse("users")
        self.now = timezone.now()

    def person(self, name, first="", last=""):
        return User.objects.create_user(username=name, email=f"{name}@example.invalid",
                                        first_name=first, last_name=last)

    def test_role_pages_keep_expected_order_for_equal_sort_fields_and_search(self):
        person = self.person("history-rows", last="Übersicht")
        fixtures = []
        for number in reversed(range(1, 42)):
            starts = self.now - timedelta(days=42-number//3)
            fixtures.append(Membership(
                id=UUID(int=number), organization=self.org, user=person, role="author",
                starts_at=starts, ends_at=self.now + timedelta(days=4),
                revoked_at=self.now - timedelta(hours=5),
            ))
        Membership.objects.bulk_create(fixtures)
        Membership.objects.create(organization=self.other, user=person, role="author")
        actual = []
        query = person.email
        for number, size, label in ((1, 20, "Rollenzuordnungen 1–20 von 41"),
                                    (2, 20, "Rollenzuordnungen 21–40 von 41"),
                                    (3, 1, "Rollenzuordnungen 41–41 von 41")):
            response = self.client.get(self.route, {"q": query, "page": number})
            self.assertEqual(response.status_code, 200)
            rows = response.context["page"]
            self.assertEqual(len(rows), size)
            actual.extend(row.pk for row in rows)
            self.assertContains(response, label)
            self.assertContains(response, "<h3 class=\"ui-item-title\">Übersicht</h3>", html=True, count=size)
            self.assertContains(response, "Entzogen am:", count=size)
            stamp = timezone.localtime(fixtures[0].revoked_at)
            self.assertContains(response, f'Entzogen am: <time datetime="{date_format(stamp, "c")}">{date_format(stamp, "d.m.Y, H:i")} Uhr</time>', count=size)
            self.assertNotContains(response, "Rolle bearbeiten:")
            self.assertContains(response, 'action="' + self.route + '#users-title"')
            self.assertContains(response, 'href="' + self.route + '#users-title">Suche löschen')
            self.assertContains(response, 'id="users-title" tabindex="-1"')
            pagination = [a for a in Links(response).entries if a.get("rel") in ("prev", "next")]
            self.assertEqual({a["rel"] for a in pagination}, ({"prev"} if number > 1 else set()) |
                             ({"next"} if number < 3 else set()))
            for link in pagination:
                target = urlsplit(link["href"])
                self.assertEqual(target.fragment, "users-title")
                self.assertEqual(parse_qs(target.query), {
                    "page": [str(number + (1 if link["rel"] == "next" else -1))], "q": [query],
                })
        expected = [r.pk for r in sorted(fixtures, key=lambda x: (x.starts_at, x.pk))]
        self.assertEqual(actual, expected)
        empty = self.client.get(self.route, {"q": "nicht-vorhanden"})
        self.assertContains(empty, 'href="' + self.route + '#users-title">Alle Rollenzuordnungen anzeigen')

    def test_names_and_actual_role_and_invitation_status_dates(self):
        people = (
            (self.person("history-first", first="Nurvorname"), "Nurvorname"),
            (self.person("history-last", last="Nurnachname"), "Nurnachname"),
            (self.person("history-blank", first=" ", last=" "), "history-blank@example.invalid"),
        )
        for person, expected in people:
            Membership.objects.create(organization=self.org, user=person, role="author")
            response = self.client.get(self.route, {"q": person.email})
            self.assertContains(response, f'<h3 class="ui-item-title">{expected}</h3>', html=True)
            note = f'<p class="ui-item-note">{person.email}</p>'
            if expected == person.email:
                self.assertNotContains(response, note, html=True)
            else:
                self.assertContains(response, note, html=True, count=1)
            self.assertContains(response, "Rolle bearbeiten:")
            self.assertNotContains(response, "Entzogen am:")

        records = []
        for number in range(1, 26):
            records.append(Invitation(
                id=UUID(int=1000+number), organization=self.org, email=f"invitation-{number:02}@example.invalid",
                role="member", invited_by=self.admin, token_digest=f"{number:064x}",
                expires_at=self.now + timedelta(days=3),
            ))
        records[-1].accepted_at = self.now - timedelta(hours=4)
        records[-2].revoked_at = self.now - timedelta(hours=3)
        records[-3].expires_at = self.now - timedelta(hours=2)
        Invitation.objects.bulk_create(records)
        Invitation.objects.filter(organization=self.org).update(created_at=self.now - timedelta(days=1))
        foreign = Invitation.objects.create(organization=self.other, email="foreign-history@example.invalid",
            role="member", invited_by=self.admin, token_digest="f" * 64, expires_at=self.now + timedelta(days=3))
        response = self.client.get(self.route)
        self.assertEqual([x.pk for x in response.context["invitations"]],
                         [x.pk for x in reversed(records[-20:])])
        self.assertNotContains(response, foreign.email)
        self.assertNotContains(response, records[0].email)
        self.assertContains(response, "Ursprünglicher Linkablauf:", count=2)
        self.assertContains(response, "Angenommen am:", count=1)
        self.assertContains(response, "Zurückgezogen am:", count=1)
        self.assertContains(response, "Link abgelaufen am:", count=1)
        self.assertContains(response, "Link gültig bis:", count=17)
        for marker, stamp in (("Angenommen am:", records[-1].accepted_at),
                              ("Zurückgezogen am:", records[-2].revoked_at)):
            local = date_format(timezone.localtime(stamp), "d.m.Y, H:i")
            self.assertContains(response, f"{marker} <time datetime=\"{date_format(timezone.localtime(stamp), 'c')}\">{local} Uhr</time>")
        for closed in records[-2:]:
            self.assertNotContains(response, reverse("remove_invitation", args=[closed.pk]))
        self.assertContains(response, reverse("remove_invitation", args=[records[-4].pk]))
        self.assertEqual(Invitation.objects.count(), 26)
