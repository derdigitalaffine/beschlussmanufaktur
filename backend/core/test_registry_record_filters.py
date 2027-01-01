from datetime import date

from django.conf import settings
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from .models import (
    AuditEvent, Mandate, Membership, Organization, OrganizationRelation,
    RegistryRecord, User,
)


@override_settings(SERVER_ROLE="internal")
class RegistryRecordFiltersTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Testverwaltung", kind="association")
        self.other = Organization.objects.create(name="Andere Gemeinde", kind="municipality")
        self.admin = User.objects.create_user(username="filter-admin", email="filter@example.invalid")
        self.context = Membership.objects.create(
            user=self.admin, organization=self.org, role="organization_admin",
        )
        Membership.objects.create(
            user=self.admin, organization=self.other, role="organization_admin",
        )
        self.client = Client(enforce_csrf_checks=True)
        self.client.force_login(self.admin)
        session = self.client.session
        session["context_id"] = str(self.context.pk)
        session.save()
        self.url = reverse("registry")

    def record(self, kind, name, **kwargs):
        return RegistryRecord.objects.create(
            organization=self.org, kind=kind, name=name, **kwargs,
        )

    def result(self, params=None):
        response = self.client.get(self.url, params or {})
        self.assertEqual(response.status_code, 200)
        return response

    def assert_records(self, response, expected, total=None):
        self.assertEqual({row.pk for row in response.context["records"]},
                         {row.pk for row in expected})
        self.assertEqual(response.context["record_total"], total)
        section = response.content.decode().split('id="stammdaten"', 1)[1].split('</section>', 1)[0]
        for row in expected:
            self.assertIn(f'href="{reverse("registry_edit", args=["record", row.pk])}"', section)
        return section

    def test_all_seven_types_combined_name_and_archive_filters_stay_in_active_org(self):
        rows = [
            self.record(kind, f"Gemeinsam {kind}", **(
                {"starts_on": date(2027, 1, 1), "ends_on": date(2030, 12, 31)}
                if kind == "term" else {}
            ))
            for kind in RegistryRecord.Kind.values
        ]
        duplicate = self.record("room", "Gemeinsam room", archived=True)
        special = self.record("room", "Ratssaal & Bühne")
        outsider = RegistryRecord.objects.create(
            organization=self.other, kind="room", name="Gemeinsam room",
        )
        count = len(rows)+2
        before = (RegistryRecord.objects.count(), AuditEvent.objects.count())
        self.assert_records(self.result(), rows+[duplicate, special])
        for kind, row in zip(RegistryRecord.Kind.values, rows):
            with self.subTest(kind=kind):
                response = self.result({"record_kind": kind})
                expected = [row, duplicate, special] if kind == "room" else [row]
                section = self.assert_records(response, expected, count)
                self.assertIn(f'value="{kind}" selected', section)
                self.assertIn(f"{len(expected)} von {count} Stammdatensätze angezeigt", section)
                self.assertNotIn(str(outsider.pk), section)
        response = self.result({
            "record_kind": "room", "record_q": " gemeinsam ROOM ", "record_archive": "archived",
        })
        section = self.assert_records(response, [duplicate], count)
        self.assertIn('value="gemeinsam ROOM"', section)
        self.assertIn('value="archived" selected', section)
        self.assertIn("Historisch archiviert", section)
        response = self.result({
            "record_kind": "room", "record_q": "Gemeinsam", "record_archive": "unarchived",
        })
        self.assert_records(response, [rows[RegistryRecord.Kind.values.index("room")]], count)
        response = self.result({"record_q": "Ratssaal & Bühne"})
        section = self.assert_records(response, [special], count)
        self.assertIn("Ratssaal &amp; Bühne", section)
        self.assertEqual((RegistryRecord.objects.count(), AuditEvent.objects.count()), before)

    def test_invalid_filters_null_results_and_empty_register_are_distinct(self):
        empty = self.result()
        self.assertContains(empty, "Das Register ist noch leer")
        self.assertNotContains(empty, "Keine passenden Stammdatensätze")
        row = self.record("room", "X"*100)
        bad = self.result({"record_kind": "ungenutzt", "record_archive": "unbekannt"})
        self.assert_records(bad, [row])
        self.assertContains(bad, "Der Artfilter wurde zurückgesetzt.")
        self.assertContains(bad, "Der Archivfilter wurde zurückgesetzt.")
        self.assertContains(bad, 'href="/stammdaten/#records-title"')
        limited = self.result({"record_q": "X"*101})
        self.assert_records(limited, [row], 1)
        self.assertContains(limited, "auf 100 Zeichen begrenzt")
        missing = self.result({"record_q": "Unauffindbar", "record_archive": "archived"})
        self.assert_records(missing, [], 1)
        self.assertContains(missing, "Keine passenden Stammdatensätze")
        self.assertNotContains(missing, "Das Register ist noch leer")
        self.assertContains(missing, 'href="/stammdaten/#records-title"')
        self.assertContains(missing, 'action="/stammdaten/#records-title"')

    def test_filtered_registry_keeps_mandates_relations_and_native_relation_post(self):
        term = self.record("term", "Testperiode", starts_on=date(2027, 1, 1), ends_on=date(2030, 12, 31))
        committee = self.record("committee", "Testrat")
        function = self.record("function", "Mitglied")
        person = self.record("person", "Testperson")
        room = self.record("room", "Testpavillon")
        mandate = Mandate.objects.create(
            committee=committee, term=term, function=function, person=person,
            starts_on=term.starts_on, ends_on=term.ends_on,
        )
        page = self.result({"record_kind": "room"})
        self.assert_records(page, [room], 5)
        self.assertContains(page, reverse("registry_edit", args=["mandate", mandate.pk]))
        self.assertContains(page, "Andere Gemeinde")
        # Actual CSRF-protected POST to the current filtered URL.
        token = self.client.cookies[settings.CSRF_COOKIE_NAME].value
        data = {"target": str(self.other.pk), "description": "Gemeinsame Verwaltung",
                "responsibility": "Teststelle", "starts_on": "2030-07-14",
                "ends_on": "2030-07-12", "csrfmiddlewaretoken": token}
        url = self.url+"?record_kind=room"
        bad = self.client.post(url, data)
        self.assert_records(bad, [room], 5)
        self.assertContains(bad, "Ungültiger Zeitraum.")
        self.assertContains(bad, 'value="Gemeinsame Verwaltung"')
        self.assertContains(bad, reverse("registry_edit", args=["mandate", mandate.pk]))
        self.assertFalse(OrganizationRelation.objects.exists())
        data["ends_on"] = "2030-07-19"
        self.assertRedirects(self.client.post(url, data), self.url)
        relation = OrganizationRelation.objects.get(source=self.org, target=self.other)
        self.assertEqual(relation.ends_on, date(2030, 7, 19))
        filtered = self.result({"record_kind": "room"})
        self.assert_records(filtered, [room], 5)
        self.assertContains(filtered, reverse("relation_edit", args=[relation.pk]))
        self.assertContains(filtered, "Gemeinsame Verwaltung")
        self.assertContains(filtered, reverse("registry_edit", args=["mandate", mandate.pk]))
        self.assertEqual(RegistryRecord.objects.count(), 5)
        # A non-admin membership cannot use the same filter route.
        member = Membership.objects.create(user=self.admin, organization=self.org, role="member")
        session = self.client.session
        session["context_id"] = str(member.pk)
        session.save()
        self.assertEqual(self.client.get(self.url, {"record_kind": "room"}).status_code, 403)
