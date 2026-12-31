from datetime import date

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from .models import Mandate, Membership, Organization, RegistryRecord, User


class RegistryMandateQueriesTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="registry-query-admin", email="registry-query@example.org")
        self.org = Organization.objects.create(name="Fiktive Testgemeinde", kind="municipality")
        self.context = Membership.objects.create(
            user=self.user, organization=self.org, role="organization_admin"
        )
        self.client.force_login(self.user)
        session = self.client.session
        session["context_id"] = str(self.context.pk)
        session.save()
        self.start, self.end = date(2024, 1, 1), date(2029, 12, 31)
        self.committee = self.record("committee", "Testrat")
        self.term = self.record("term", "Testperiode", starts_on=self.start, ends_on=self.end)
        self.function = self.record("function", "Testfunktion")

    def record(self, kind, name, **kwargs):
        return RegistryRecord.objects.create(
            organization=self.org, kind=kind, name=name, **kwargs
        )

    def person_mandate(self, name, replaces=None):
        person = self.record("person", name)
        mandate = Mandate(
            committee=self.committee, term=self.term, function=self.function,
            person=person, starts_on=self.start, ends_on=self.end, substitutes_for=replaces,
        )
        mandate.full_clean()
        mandate.save()
        return mandate

    def get_registry(self):
        # Capture the fully rendered authenticated HTTP response, not an isolated
        # queryset: the former template dereferenced each substitute target.
        with CaptureQueriesContext(connection) as captured:
            response = self.client.get(reverse("registry"))
        self.assertEqual(response.status_code, 200)
        queries = [
            query["sql"] for query in captured.captured_queries
            if 'FROM "core_mandate"' in query["sql"]
        ]
        return response, queries

    def test_substitute_rows_do_not_trigger_one_query_each(self):
        principal = self.person_mandate("Reguläres Mandat Testperson")
        response, baseline = self.get_registry()
        self.assertContains(response, "<span>Vertretung</span>", count=0, html=True)
        self.assertContains(response, "Reguläres Mandat Testperson")
        self.assertEqual(len(baseline), 1)
        for nr in range(1, 25):
            with self.subTest(nr=nr):
                substitute = self.person_mandate(f"Vertretende Testperson {nr:02}", principal)
                if nr not in (1, 8, 24):
                    continue
                response, queries = self.get_registry()
                self.assertEqual(len(queries), len(baseline))
                self.assertContains(response, "<span>Vertretung</span>", count=nr, html=True)
                self.assertContains(response, reverse("registry_edit", args=["mandate", substitute.pk]))
                self.assertContains(response, f"Vertretende Testperson {nr:02}")
                self.assertContains(response, reverse("registry_edit", args=["mandate", principal.pk]))
                self.assertContains(response, "Reguläres Mandat Testperson")
                self.assertEqual(len(response.context["mandates"]), nr + 1)
                # Rendering should not fill the nullable self-FK relationship
                # cache: only its already loaded id is needed for the badge.
                self.assertTrue(all(
                    "substitutes_for" not in mandate._state.fields_cache
                    for mandate in response.context["mandates"]
                ))
