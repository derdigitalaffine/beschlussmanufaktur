from datetime import date

from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from .models import Membership, Organization, PersonProfile, PublicRecord, User


@override_settings(SERVER_ROLE="internal")
class PersonProfileWorklistTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Beispiel", kind="association")
        self.user = User.objects.create_user(username="verwaltung", email="verwaltung@example.test")
        self.context = Membership.objects.create(user=self.user, organization=self.org,
                                                  role="organization_admin")
        self.client.force_login(self.user)
        session = self.client.session
        session["context_id"] = str(self.context.pk)
        session.save()

    def create(self, **kwargs):
        return PersonProfile.objects.create(organization=self.org, name="Gleicher Name", **kwargs)

    def test_list_loads_no_photo_or_account_payload_and_stays_one_query(self):
        url = reverse("person_profiles")
        foreign = Organization.objects.create(name="Andere Gemeinde", kind="association")
        PersonProfile.objects.create(organization=foreign, name="Andere Person")
        profiles = []
        for count in (0, 1, 24):
            for i in range(len(profiles), count):
                profiles.append(self.create(function=f"Funktion {i}", faction=f"Gruppe {i}",
                                            photo="A" * 100000, contact="Nicht im Listeninhalt"))
            with CaptureQueriesContext(connection) as captured:
                response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            table = PersonProfile._meta.db_table
            selects = [q["sql"] for q in captured.captured_queries
                       if f'FROM "{table}"' in q["sql"] and q["sql"].lstrip().upper().startswith("SELECT")]
            self.assertEqual(len(selects), 1, selects)
            select = selects[0].split(" FROM ", 1)[0]
            for field in ("photo", "contact", "user_id", "identity_id", "public_fields"):
                self.assertNotIn(f'"{field}"', select)
            rows = list(response.context["profiles"])
            self.assertEqual([x.pk for x in rows], sorted((x.pk for x in profiles), key=str))
            self.assertTrue(all({"photo", "contact", "user_id", "identity_id"} <= row.get_deferred_fields()
                                for row in rows))
            self.assertNotContains(response, "Andere Person")
            self.assertNotContains(response, "Nicht im Listeninhalt")
            for profile in profiles:
                self.assertContains(response, f'href="{reverse("person_profile", args=[profile.pk])}#person-heading"',
                                    count=1)
                self.assertContains(response, f'aria-labelledby="profile-link-{profile.pk} profile-context-{profile.pk}"',
                                    count=1)

    def test_create_edit_and_invalid_post_are_distinct_without_freigabe_change(self):
        profile = self.create(function="Ratsmitglied", faction="Gruppe A", published=True,
                              starts_on=date(2025, 1, 1), public_fields=["name"])
        list_url = reverse("person_profiles")
        edit_url = reverse("person_profile", args=[profile.pk])
        create_page = self.client.get(list_url)
        self.assertContains(create_page, "Neue Person erfassen")
        self.assertContains(create_page, "Zur Veröffentlichung freigegeben")
        self.assertContains(create_page, "nicht den aktuellen Stand im Bürgerportal")
        self.assertContains(create_page, "Ratsmitglied · Gruppe A · Amtszeit: ab 01.01.2025")
        edit_page = self.client.get(edit_url)
        self.assertContains(edit_page, "Person bearbeiten")
        self.assertContains(edit_page, f'href="{list_url}#profiles-title">Bearbeitung verlassen')
        self.assertContains(edit_page, 'name="csrfmiddlewaretoken"')
        self.assertContains(edit_page, 'name="expected_version"')
        rejected = self.client.post(edit_url, {
            "name": "Noch nicht gespeichert", "expected_version": profile.version,
            "reason": "", "starts_on": "2027-01-02", "ends_on": "2027-01-01",
            "public_fields": ["name"],
        })
        self.assertEqual(rejected.status_code, 200)
        self.assertContains(rejected, "Änderungen nicht gespeichert. Bitte korrigieren Sie:")
        self.assertContains(rejected, "Amtszeitende liegt vor Beginn.")
        self.assertContains(rejected, 'href="#id_reason"')
        self.assertContains(rejected, 'value="Noch nicht gespeichert"')
        profile.refresh_from_db()
        self.assertEqual(profile.name, "Gleicher Name")
        self.assertTrue(profile.published)
        self.assertEqual(profile.public_fields, ["name"])
        self.assertEqual(profile.version, 1)
        self.assertFalse(PublicRecord.objects.exists())
