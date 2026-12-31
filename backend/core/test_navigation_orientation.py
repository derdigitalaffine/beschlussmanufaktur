import re

from django.test import TestCase, override_settings
from django.urls import reverse

from .models import Membership, Organization, User
from .shell import _navigation_section


@override_settings(SERVER_ROLE="internal")
class NavigationOrientationTests(TestCase):
    def setUp(self):
        org = Organization.objects.create(name="Fiktive Gemeinde", kind="municipality")
        self.admin = User.objects.create_user(username="menu-admin", email="menu-admin@example.invalid")
        self.clerk = User.objects.create_user(username="menu-clerk", email="menu-clerk@example.invalid")
        self.admin_context = Membership.objects.create(
            user=self.admin, organization=org, role="organization_admin",
        )
        self.clerk_context = Membership.objects.create(
            user=self.clerk, organization=org, role="clerk",
        )

    def sign_in_as(self, user, context):
        self.client.force_login(user)
        session = self.client.session
        session["context_id"] = str(context.pk)
        session.save()

    def menu(self, route):
        response = self.client.get(reverse(route))
        self.assertEqual(response.status_code, 200, route)
        match = re.search(r'<nav class="global-nav"[^>]*>(.*?)</nav>',
                          response.content.decode("utf-8"), flags=re.DOTALL)
        self.assertIsNotNone(match, route)
        return match.group(1)

    def test_native_parent_location_on_actual_authorized_admin_pages(self):
        self.sign_in_as(self.admin, self.admin_context)
        for route, expected, marker in (
            ("create_organization", "registry", "location"),
            ("portal_configure", "users", "location"),
            ("mail_inbox", "users", "location"),
            ("users", "users", "page"),
            ("registry", "registry", "page"),
        ):
            with self.subTest(route=route):
                menu = self.menu(route)
                links = re.findall(r'<a href="([^"]+)" aria-current="([^"]+)"', menu)
                self.assertEqual(links, [(reverse(expected), marker)])
                self.assertIn(f'href="{reverse("registry")}"', menu)
                self.assertIn(f'href="{reverse("users")}"', menu)

    def test_non_admin_native_navigation_has_no_admin_menu_links(self):
        self.sign_in_as(self.clerk, self.clerk_context)
        menu = self.menu("templates")
        self.assertEqual(re.findall(r'<a href="([^"]+)" aria-current="([^"]+)"', menu),
                         [(reverse("templates"), "page")])
        self.assertNotIn(f'href="{reverse("users")}"', menu)
        self.assertNotIn(f'href="{reverse("registry")}"', menu)

    def test_remaining_native_route_classification_has_no_invented_root(self):
        for route, section in (
            ("external_records", "templates"), ("propose", "templates"),
            ("replica_document", "templates"), ("tls_management", "users"),
            ("recovery_admin", "users"), ("emergency_review", "users"),
            ("relation_edit", "registry"), ("security", None),
            ("emergency_request", None), ("unknown_route", None),
        ):
            with self.subTest(route=route):
                self.assertEqual(_navigation_section(route), section)
