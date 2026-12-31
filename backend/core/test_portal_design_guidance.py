from django.test import TestCase, override_settings
from django.urls import reverse

from .models import Membership, Organization, PortalConfiguration, User
from .portal_configuration import contrast_against_white


@override_settings(SERVER_ROLE="internal")
class PortalDesignGuidanceTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Beispiel", kind="association")
        self.admin = User.objects.create_user(username="verwaltung", email="verwaltung@example.test")
        self.context = Membership.objects.create(user=self.admin, organization=self.org,
                                                  role="organization_admin")
        self.client.force_login(self.admin)
        session = self.client.session
        session["context_id"] = str(self.context.pk)
        session.save()
        self.url = reverse("portal_configure")

    def test_default_and_saved_color_explained_without_live_claim(self):
        response = self.client.get(self.url)
        self.assertContains(response, "Vorgabewert für neue Konfiguration")
        self.assertContains(response, "Mindestkontrast 4,5 : 1 erfüllt.")
        self.assertContains(response, "keine vollständige Barrierefreiheitsprüfung oder Live-Vorschau")
        self.assertContains(response, "DNS, Routing und TLS zusätzlich einrichten")
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        self.assertContains(response, 'name="expected_version"')
        self.assertEqual(PortalConfiguration.objects.count(), 0)
        portal = PortalConfiguration.objects.create(
            organization_id=self.org.pk, color="#767676",
            organizations=[str(self.org.pk)], domains=["rat.example.test"],
        )
        response = self.client.get(self.url)
        self.assertContains(response, "Gespeicherte Hauptfarbe")
        self.assertContains(response, "Mindestkontrast 4,5 : 1 erfüllt.")
        self.assertContains(response, "Nur jeweiliger Domainname")
        self.assertContains(response, "Fachliche Veröffentlichungsfreigaben bleiben gesondert erforderlich.")
        self.assertAlmostEqual(response.context["color_ratio"], contrast_against_white("#767676"))
        portal.refresh_from_db()
        self.assertEqual(portal.version, 1)

    def test_rejected_color_diagnosis_reuses_exact_validation_without_saving(self):
        portal = PortalConfiguration.objects.create(
            organization_id=self.org.pk, color="#245846",
            organizations=[str(self.org.pk)], domains=["rat.example.test"],
        )
        for color, phrase, ratio_expected in (
            ("#777777", "Mindestkontrast 4,5 : 1 unterschritten", 4.478089),
            ("#ffffff", "Mindestkontrast 4,5 : 1 unterschritten", 1.0),
            ("nicht-hex", "Kein Kontrastwert ermittelbar", None),
        ):
            with self.subTest(color=color):
                response = self.client.post(self.url, {
                    "title": "Nicht gespeicherter Test", "color": color,
                    "scope": [str(self.org.pk)], "domains_text": "rat.example.test",
                    "expected_version": portal.version,
                })
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, "Übermittelter, nicht gespeicherter Farbwert")
                self.assertContains(response, phrase)
                self.assertTrue(response.context["form"].errors)
                self.assertFalse(response.context["color_passes"])
                if ratio_expected is None:
                    self.assertIsNone(response.context["color_ratio"])
                else:
                    self.assertAlmostEqual(response.context["color_ratio"], ratio_expected, places=5)
                portal.refresh_from_db()
                self.assertEqual(portal.color, "#245846")
                self.assertEqual(portal.version, 1)
        self.assertGreaterEqual(contrast_against_white("#767676"), 4.5)
        self.assertLess(contrast_against_white("#777777"), 4.5)
