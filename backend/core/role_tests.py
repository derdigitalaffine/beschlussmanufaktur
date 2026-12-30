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

    def test_protected_workspace_lists_only_permitted_document_versions(self):
        if settings.SERVER_ROLE != "protected":
            self.skipTest("Separate protected-role process required")
        from django.utils import timezone
        from .models import ExchangeState, ExternalDocument, Membership, Organization, User

        organization = Organization.objects.create(name="Musterverband", kind="association")
        member = User.objects.create_user(username="synthetic-reader", email="reader@example.invalid")
        context = Membership.objects.create(organization=organization, user=member, role="member")
        ExchangeState.objects.create(channel="protected", revision=1, received_at=timezone.now())
        visible = ExternalDocument.objects.create(id=uuid4(), organization_id=organization.id,
            title="Mustervorlage zum Schulweg", number="2026/41", version=7,
            markdown="Beispiel", permissions={str(context.pk): ["read"]})
        ExternalDocument.objects.create(id=uuid4(), organization_id=organization.id,
            title="Unfreigegebene Vorlage zum Schulweg", version=9,
            markdown="Nicht anzeigen", permissions={})
        self.client.force_login(member)
        session = self.client.session
        session["context_id"] = str(context.pk)
        session.save()
        response = self.client.get("/mein-bereich/", {"q": "Schulweg"})
        self.assertContains(response, visible.title)
        self.assertContains(response, "2026/41")
        self.assertContains(response, "Fassung 7")
        self.assertNotContains(response, "Unfreigegebene Vorlage")
        self.assertNotContains(response, "Fassung 9")

    def test_protected_registry_proposal_keeps_navigation_and_form_errors(self):
        if settings.SERVER_ROLE != "protected":
            self.skipTest("Separate protected-role process required")
        from django.test import Client
        from django.utils import timezone
        from .models import AccessGrant, ExchangeState, Membership, Organization, RegistryRecord, RemoteChange, User

        organization = Organization.objects.create(name="Musterverband", kind="association")
        member = User.objects.create_user(username="synthetic-proposer", email="proposer@example.invalid")
        context = Membership.objects.create(organization=organization, user=member, role="member")
        ExchangeState.objects.create(channel="protected", revision=1, received_at=timezone.now())
        record = RegistryRecord.objects.create(organization=organization, kind="committee",
                                               name="Mustergremium", details="Bisheriger Stand", version=7)
        AccessGrant.objects.create(organization=organization, membership=context, resource_kind="registry",
                                   resource_id=record.pk, actions=["read", "edit"], reason="Synthetische Testzuweisung")
        self.client = Client(enforce_csrf_checks=True)
        self.client.force_login(member)
        session = self.client.session
        session["context_id"] = str(context.pk)
        session.save()
        url = reverse("propose", args=[record.pk])
        back = reverse("external_records")

        initial = self.client.get(url)
        self.assertEqual(initial.status_code, 200)
        csrf = self.client.cookies[settings.CSRF_COOKIE_NAME].value
        invalid = self.client.post(url, {
            "content": "Vorgeschlagener Stand", "reason": "", "base_version": 7,
            "csrfmiddlewaretoken": csrf,
        })
        for response in (initial, invalid):
            self.assertContains(response, f'href="{back}"', count=2)
            self.assertContains(response, "Zurück zu den Unterlagen")
            self.assertContains(response, "Vorschlag speichern")
            self.assertContains(response, "intern geprüft")
            self.assertNotContains(response, "Stammdaten speichern")
            for field in ("content", "reason", "base_version", "csrfmiddlewaretoken"):
                self.assertContains(response, f'name="{field}"')
            self.assertContains(response, 'method="post"')
        self.assertIn("reason", response.context["form"].errors)
        self.assertContains(response, "Vorgeschlagener Stand")
        self.assertFalse(RemoteChange.objects.filter(resource_id=record.pk).exists())
        self.assertContains(self.client.get(back), record.name)
        record.refresh_from_db()
        self.assertEqual((record.details, record.version), ("Bisheriger Stand", 7))

        # Submit the corrected form through the existing protected POST contract.
        # The same return destination must work after validation and success.
        submitted = self.client.post(url, {
            "content": "Vorgeschlagener Stand", "reason": "Synthetische Begründung", "base_version": 7,
            "csrfmiddlewaretoken": csrf,
        }, follow=True)
        self.assertRedirects(submitted, back)
        self.assertContains(submitted, record.name)
        change = RemoteChange.objects.get(resource_id=record.pk)
        self.assertEqual(
            (change.resource_kind, change.organization_id, change.context_id, change.actor_id, change.base_version),
            ("registry", organization.pk, context.pk, member.pk, 7),
        )
        self.assertEqual((change.content, change.reason, change.state),
                         ("Vorgeschlagener Stand", "Synthetische Begründung", "pending"))
        record.refresh_from_db()
        self.assertEqual((record.details, record.version), ("Bisheriger Stand", 7))

    def test_protected_document_proposal_keeps_navigation_and_form_errors(self):
        if settings.SERVER_ROLE != "protected":
            self.skipTest("Separate protected-role process required")
        from django.test import Client
        from django.utils import timezone
        from .models import ExchangeState, ExternalDocument, Membership, Organization, RemoteChange, User

        organization = Organization.objects.create(name="Musterverband", kind="association")
        member = User.objects.create_user(username="synthetic-document-proposer", email="proposal@example.invalid")
        context = Membership.objects.create(organization=organization, user=member, role="member")
        ExchangeState.objects.create(channel="protected", revision=1, received_at=timezone.now())
        document = ExternalDocument.objects.create(
            id=uuid4(), organization_id=organization.pk, title="Mustervorlage zum Schulweg",
            number="2026/41", version=7, markdown="Freigegebener Stand",
            permissions={str(context.pk): ["read", "edit"]},
        )
        self.client = Client(enforce_csrf_checks=True)
        self.client.force_login(member)
        session = self.client.session
        session["context_id"] = str(context.pk)
        session.save()
        url = reverse("replica_propose", args=[document.pk])
        back = reverse("replica_document", args=[document.pk])

        initial = self.client.get(url)
        self.assertEqual(initial.status_code, 200)
        csrf = self.client.cookies[settings.CSRF_COOKIE_NAME].value
        invalid = self.client.post(url, {
            "content": "Vorgeschlagener Stand", "reason": "", "version": 7,
            "csrfmiddlewaretoken": csrf,
        })
        for response in (initial, invalid):
            self.assertContains(response, f'href="{back}"', count=2)
            self.assertContains(response, "Zurück zur Vorlage")
            self.assertContains(response, "Vorschlag speichern")
            self.assertContains(response, "intern geprüft")
            self.assertNotContains(response, "Stammdaten speichern")
            self.assertNotContains(response, "Zurück zu den Unterlagen")
            for field in ("content", "reason", "version", "csrfmiddlewaretoken"):
                self.assertContains(response, f'name="{field}"')
            self.assertContains(response, 'method="post"')
        self.assertIn("reason", invalid.context["form"].errors)
        self.assertContains(invalid, "Vorgeschlagener Stand")
        self.assertFalse(RemoteChange.objects.filter(resource_id=document.pk).exists())
        self.assertContains(self.client.get(back), document.title)
        document.refresh_from_db()
        self.assertEqual((document.markdown, document.version), ("Freigegebener Stand", 7))

        submitted = self.client.post(url, {
            "content": "Vorgeschlagener Stand", "reason": "Synthetische Begründung", "version": 7,
            "csrfmiddlewaretoken": csrf,
        }, follow=True)
        self.assertRedirects(submitted, back)
        self.assertContains(submitted, document.title)
        change = RemoteChange.objects.get(resource_id=document.pk)
        self.assertEqual(
            (change.resource_kind, change.organization_id, change.context_id, change.actor_id, change.base_version),
            ("template", organization.pk, context.pk, member.pk, 7),
        )
        self.assertEqual((change.content, change.reason, change.state),
                         ("Vorgeschlagener Stand", "Synthetische Begründung", "pending"))
        document.refresh_from_db()
        self.assertEqual((document.markdown, document.version), ("Freigegebener Stand", 7))
