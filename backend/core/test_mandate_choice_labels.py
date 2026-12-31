from datetime import date

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from .models import Mandate, Membership, Organization, RegistryRecord, User
from .registry import MandateForm


class MandateChoiceLabelsTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Fiktive Gemeinde", kind="municipality")
        self.admin = User.objects.create_user(username="choice-admin", email="choice-admin@example.invalid")
        self.context = Membership.objects.create(
            user=self.admin, organization=self.org, role="organization_admin"
        )
        self.client.force_login(self.admin)
        session = self.client.session
        session["context_id"] = str(self.context.pk)
        session.save()
        self.start, self.end = date(2024, 1, 1), date(2029, 12, 31)
        self.committee = self.record("committee", "Testrat")
        self.term = self.record("term", "Testperiode", starts_on=self.start, ends_on=self.end)
        self.function = self.record("function", "Mitglied")
        self.url = reverse("registry_new", args=["mandate"])

    def record(self, kind, name, **kwargs):
        return RegistryRecord.objects.create(organization=self.org, kind=kind, name=name, **kwargs)

    def mandate(self, name, **kwargs):
        attributes = dict(committee=self.committee, term=self.term, function=self.function,
                          starts_on=self.start, ends_on=self.end)
        attributes.update(kwargs)
        if "user" not in attributes:
            attributes["person"] = self.record("person", name)
        return Mandate.objects.create(**attributes)

    def test_choice_labels_and_performance_for_regular_appointments(self):
        principal = self.mandate("Gleichnamige Testperson")
        original = "Gleichnamige Testperson · Testrat · Testperiode · Mitglied · 01.01.2024–31.12.2029"
        self.assertContains(self.client.get(self.url), original)
        for nr in range(1, 24):
            self.mandate(f"Testperson {nr:02}")
            if nr not in (1, 7, 23):
                continue
            with self.subTest(nr=nr):
                field = MandateForm(organization=self.org).fields["substitutes_for"]
                with CaptureQueriesContext(connection) as captured:
                    choices = {str(value): label for value, label in field.choices}
                self.assertEqual(len(captured), 1)
                self.assertEqual(len(choices), nr + 2)  # includes the blank option
                self.assertEqual(choices[str(principal.pk)], original)
                self.assertIn(f"Testperson {nr:02} · Testrat", " ".join(choices.values()))
                response = self.client.get(self.url)
                self.assertContains(response, original)
                self.assertContains(response, f'Testperson {nr:02} · Testrat')
                self.assertNotContains(response, "Mandate object (")

    def test_ordinary_choice_and_post_preserve_selected_mandate(self):
        first = self.mandate("Gleichnamige Testperson")
        second = self.mandate("Gleichnamige Testperson", starts_on=date(2025, 1, 1))
        account = User.objects.create_user(username="fixture-account", email="fixture@example.invalid",
                                           first_name="Fiktives", last_name="Konto")
        Membership.objects.create(user=account, organization=self.org, role="member")
        archived = self.mandate("", user=account, archived=True)
        self.mandate("Bereits Vertretender", substitutes_for=first)
        person = self.record("person", "Neu Vertretender")
        response = self.client.get(self.url)
        choices = {str(value): label for value, label in response.context["form"].fields["substitutes_for"].choices}
        self.assertEqual(set(choices), {"", str(first.pk), str(second.pk), str(archived.pk)})
        self.assertNotEqual(choices[str(first.pk)], choices[str(second.pk)])
        self.assertContains(response, "Fiktives Konto (fixture-account) · Testrat · Testperiode · Mitglied · 01.01.2024–31.12.2029 · Historisch archiviert")
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        result = self.client.post(self.url, {
            "committee": self.committee.pk, "term": self.term.pk, "function": self.function.pk,
            "person": person.pk, "starts_on": self.start.isoformat(), "ends_on": self.end.isoformat(),
            "substitutes_for": second.pk, "voting": "on", "expected_version": 1,
            "reason": "Synthetische Zuordnung",
        })
        self.assertRedirects(result, reverse("registry"))
        stored = Mandate.objects.get(person=person)
        self.assertEqual(stored.substitutes_for_id, second.pk)
        self.assertEqual(stored.committee_id, self.committee.pk)
        self.assertEqual(stored.term_id, self.term.pk)
        self.assertEqual(stored.version, 1)
