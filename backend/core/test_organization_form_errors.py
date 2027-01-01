"""Native organization creation error and correction contract."""
import re

from django.test import Client, TestCase, override_settings
from django.urls import reverse

from .models import AuditEvent, Membership, Organization, User


@override_settings(SERVER_ROLE="internal")
class OrganizationFormErrorTests(TestCase):
    def setUp(self):
        self.parent = Organization.objects.create(
            name="Fiktiver Verwaltungsverbund", kind="association",
        )
        self.admin = User.objects.create_user(
            username="organization-form-admin", email="organization-form-admin@example.invalid",
        )
        self.context = Membership.objects.create(
            user=self.admin, organization=self.parent, role=Membership.Role.ORGANIZATION_ADMIN,
        )
        self.client = Client(enforce_csrf_checks=True)
        self.client.force_login(self.admin)
        session = self.client.session
        session["context_id"] = str(self.context.pk)
        session.save()
        self.url = reverse("create_organization")

    def snapshot(self):
        return (
            list(Organization.objects.values_list("pk", "name", "kind", "primary_parent_id")),
            list(Membership.objects.values_list("pk", "organization_id", "user_id", "role").order_by("pk")),
            AuditEvent.objects.count(),
        )

    def token(self, response):
        return re.search(
            r'name="csrfmiddlewaretoken" value="([^"]+)"',
            response.content.decode(response.charset),
        ).group(1)

    def form_page(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["form"].is_bound)
        self.assertNotContains(response, 'id="organization-form-errors"')
        self.assertContains(response, "Pflichtfelder")
        self.assertContains(response, self.parent.name)
        return response

    def post(self, data, token):
        return self.client.post(self.url, data, HTTP_X_CSRFTOKEN=token)

    def assert_errors(self, response, fields):
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].is_bound)
        self.assertEqual(set(response.context["form"].errors), set(fields))
        self.assertContains(response, 'id="organization-form-errors"', count=1)
        self.assertContains(response, "Die Organisation wurde nicht angelegt.")
        for field in ("name", "kind"):
            self.assertContains(response, f'id="id_{field}"', count=1)
            if field in fields:
                self.assertContains(response, f'href="#id_{field}"', count=1)
            else:
                self.assertNotContains(response, f'href="#id_{field}"')

    def test_empty_and_partly_invalid_post_show_exact_error_links_without_mutation(self):
        initial = self.form_page()
        before = self.snapshot()
        for data, fields in (
            ({}, ("name", "kind")),
            ({"name": "", "kind": "municipality"}, ("name",)),
            ({"name": "Fiktive Gemeinde", "kind": "invalid"}, ("kind",)),
            ({"name": "x" * 201, "kind": "municipality"}, ("name",)),
        ):
            with self.subTest(fields=fields, length=len(data.get("name", ""))):
                response = self.post(data, self.token(initial))
                self.assert_errors(response, fields)
                for field in ("name", "kind"):
                    self.assertEqual(response.context["form"][field].value(), data.get(field))
                self.assertEqual(self.snapshot(), before)

    def test_corrected_submission_retains_existing_parent_role_and_audit_contract(self):
        initial = self.form_page()
        before = self.snapshot()
        rejected = self.post({"name": "Fiktive Gemeinde", "kind": ""}, self.token(initial))
        self.assert_errors(rejected, ("kind",))
        self.assertEqual(self.snapshot(), before)
        response = self.post({"name": "Fiktive Gemeinde", "kind": "municipality"}, self.token(rejected))
        self.assertRedirects(response, reverse("home"), fetch_redirect_response=False)
        organization = Organization.objects.get(name="Fiktive Gemeinde")
        self.assertEqual(organization.primary_parent_id, self.parent.pk)
        self.assertEqual(organization.kind, "municipality")
        membership = Membership.objects.get(organization=organization, user=self.admin)
        self.assertEqual(membership.role, Membership.Role.ORGANIZATION_ADMIN)
        self.assertEqual(Membership.objects.filter(organization=organization).count(), 1)
        event = AuditEvent.objects.get(action="organization.created", object_id=str(organization.pk))
        self.assertEqual(event.actor_id, self.admin.pk)
        self.assertEqual(event.metadata["explicit_assignment"], str(membership.pk))
        self.assertEqual(Organization.objects.count(), len(before[0]) + 1)
        self.assertEqual(Membership.objects.count(), len(before[1]) + 1)
        self.assertEqual(AuditEvent.objects.count(), before[2] + 1)
