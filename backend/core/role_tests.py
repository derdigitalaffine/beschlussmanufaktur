from django.conf import settings
from django.test import TestCase
from django.urls import reverse
from uuid import uuid4

from .models import PublicRecord

class ServerBoundaryTests(TestCase):
    def test_public_role_has_no_authentication_or_private_routes(self):
        if settings.SERVER_ROLE != "public":
            self.skipTest("Separate public-role process required")
        self.assertContains(self.client.get("/"), "Noch keine Veröffentlichungen")
        for path in ["/anmelden/", "/anmelden/code/", "/kontext/", "/organisationen/neu/", "/benutzer/", "/einladung/", "/einladung/annehmen/", "/sitzungen/", "/vorlagen/", "/stammdaten/", "/offline/identitaet/", "/offline/sitzungen/", "/offline/abgleich/", "/mein-bereich/", "/beschluesse/"]:
            self.assertEqual(self.client.get(path).status_code, 404)

    def test_protected_role_has_no_internal_administration_route(self):
        if settings.SERVER_ROLE != "protected":
            self.skipTest("Separate protected-role process required")
        self.assertEqual(self.client.get("/organisationen/neu/").status_code, 404)
        self.assertEqual(self.client.get("/benutzer/").status_code, 404)
        self.assertEqual(self.client.get("/einladung/").status_code, 404)
        self.assertEqual(self.client.get("/sitzungen/neu/").status_code, 404)
        self.assertEqual(self.client.get("/stammdaten/").status_code, 404)
        self.assertEqual(self.client.get("/vorlagen/neu/").status_code, 404)
        self.assertContains(self.client.get("/anmelden/"), "Willkommen zurück")

    def test_shared_public_portal_uses_public_layout_without_a_custom_domain(self):
        if settings.SERVER_ROLE != "public":
            self.skipTest("Separate public-role process required")
        record = PublicRecord.objects.create(id=uuid4(), organization_id=uuid4(),
                                             kind="template", title="Öffentliche Mustervorlage")
        for path in ("/", reverse("public_detail", args=[record.pk])):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertContains(response, '<body class="bm-public-ui">')
                self.assertContains(response, "Öffentliche Mustervorlage")
                self.assertNotContains(response, "mantine/shell.js")

    def test_role_specific_cookies(self):
        self.assertEqual(settings.SESSION_COOKIE_NAME, f"bm_{settings.SERVER_ROLE}_session")
        self.assertEqual(settings.CSRF_COOKIE_NAME, f"bm_{settings.SERVER_ROLE}_csrf")
