import re
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django.core.paginator import Paginator
from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.urls import resolve
from django.utils import timezone

from .forms import InvitationForm


@override_settings(SERVER_ROLE="internal")
class UsersWorkspaceUITests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.context = SimpleNamespace(
            organization=SimpleNamespace(name="Musterstadt"),
            role="organization_admin",
            get_role_display=lambda: "Organisationsverwaltung",
        )

    def render_users(self, memberships=None, invitations=None, form=None, query=""):
        request = self.factory.get("/benutzer/", {"q": query})
        request.user = SimpleNamespace(
            is_authenticated=True, username="admin", first_name="Erika", advanced_mode=False,
        )
        request.resolver_match = resolve(request.path)
        request.session = {}
        request._messages = []
        context = {
            "context": self.context,
            "page": Paginator(memberships or [], 20).get_page(1),
            "invitations": invitations or [],
            "form": form or InvitationForm(),
            "query": query,
        }
        with patch("core.shell.active_context", return_value=self.context):
            return render_to_string("users.html", context, request=request)

    def test_membership_status_and_explicit_revocation_paths(self):
        person = SimpleNamespace(
            first_name="Alex", last_name="Beispiel", email="alex@example.invalid",
            get_full_name=lambda: "Alex Beispiel",
        )
        member = SimpleNamespace(
            pk=uuid4(), user=person, get_role_display=lambda: "Sachbearbeitung",
            access_state="Aktiv", starts_at=timezone.now(),
            ends_at=None, revoked_at=None,
        )
        invitation = SimpleNamespace(
            pk=uuid4(), email="pat@example.invalid", get_role_display=lambda: "Prüfung",
            delivery_state="Offen", expires_at=timezone.now() + timedelta(days=3),
            accepted_at=None, revoked_at=None,
        )
        html = self.render_users([member], [invitation])
        for marker in (
            "Menschen &amp; Rollen", "Alex Beispiel", "Sachbearbeitung",
            "Aktiv", "Rolle bearbeiten", "Zugriff entziehen",
            "pat@example.invalid", "Einladung zurückziehen", "Person einladen",
            "Die Person erhält erst nach Annahme",
        ):
            self.assertIn(marker, html)
        self.assertIn(str(member.pk), html)
        self.assertIn(str(invitation.pk), html)
        self.assertIn('name="csrfmiddlewaretoken"', html)
        self.assertIn('name="email"', html)
        self.assertIn('name="role"', html)

    def test_role_and_invitation_links_identify_their_target(self):
        person = SimpleNamespace(first_name="Alex", last_name="Beispiel", email="alex@example.invalid")
        other = SimpleNamespace(first_name="Alex", last_name="Beispiel", email="other@example.invalid")
        now = timezone.now()
        memberships = [
            SimpleNamespace(pk=uuid4(), user=user, get_role_display=lambda: "Sachbearbeitung",
                            access_state="Aktiv", starts_at=now, ends_at=None, revoked_at=None)
            for user in (person, other)
        ]
        invitation = SimpleNamespace(
            pk=uuid4(), email="pat@example.invalid", get_role_display=lambda: "Prüfung",
            delivery_state="Offen", expires_at=now + timedelta(days=3),
            accepted_at=None, revoked_at=None,
        )
        html = self.render_users(memberships, [invitation])
        for member in memberships:
            self.assertRegex(
                html, rf'href="[^"]*{member.pk}/"\s+aria-label="Rolle bearbeiten: Sachbearbeitung für {re.escape(member.user.email)},',
            )
            self.assertRegex(
                html, rf'href="[^"]*{member.pk}/entziehen/"\s+aria-label="Zugriff entziehen: Sachbearbeitung für {re.escape(member.user.email)},',
            )
        self.assertRegex(
            html, rf'href="[^"]*{invitation.pk}/zurueckziehen/"\s+aria-label="Einladung zurückziehen: Prüfung für pat@example\.invalid,',
        )

    def test_invalid_invitation_shows_linked_errors_and_preserves_input(self):
        day = timezone.localdate() + timedelta(days=10)
        form = InvitationForm(data={
            "email": "unzulässig", "role": "author",
            "starts_at": f"{day}T10:00", "ends_at": f"{day}T09:00",
        })
        self.assertFalse(form.is_valid())
        html = self.render_users(form=form)
        self.assertLess(html.index("Einladung nicht versendet"), html.index('class="users-layout"'))
        self.assertEqual(html.count('role="alert"'), 1)
        self.assertNotIn('id="mantine-invitation"', html)
        self.assertIn('id="invitation-fallback"', html)
        for field in ("email", "ends_at"):
            self.assertIn(f'href="#id_{field}"', html)
            self.assertIn(f'aria-describedby="id_{field}_error"', html)
            self.assertEqual(html.count(f'id="id_{field}_error"'), 1)
        self.assertIn("unzulässig", html)
        self.assertIn('value="author" selected', html)
        self.assertIn(f'value="{day}T10:00"', html)
        self.assertIn(f'value="{day}T09:00"', html)
        self.assertIn("Nach Name oder E-Mail suchen", html)

    def test_non_field_invitation_failure_keeps_native_form_and_action(self):
        form = InvitationForm(data={"email": "einladung@example.invalid", "role": "author"})
        self.assertTrue(form.is_valid())
        form.add_error(None, "Versand gerade nicht verfügbar.")
        html = self.render_users(form=form)
        self.assertIn("Versand gerade nicht verfügbar.", html)
        self.assertIn('href="#person-einladen">Zurück zum Einladungsformular', html)
        self.assertIn("einladung@example.invalid", html)
        self.assertNotIn('id="mantine-invitation"', html)
        self.assertIn('id="mantine-invitation"', self.render_users())

    def test_empty_state_explains_access_after_acceptance(self):
        html = self.render_users()
        self.assertIn("Keine passenden Rollenzuordnungen", html)
        self.assertIn("Erste Person einladen", html)
        self.assertIn("Noch keine Einladungen versendet", html)
        self.assertIn("erst nach ihrer ausdrücklichen Annahme", html)
