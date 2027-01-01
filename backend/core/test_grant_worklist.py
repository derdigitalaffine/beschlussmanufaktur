from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import AccessGrant, Membership, Organization, User


@override_settings(SERVER_ROLE="internal")
class GrantWorklistTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Beispiel", kind="association")
        self.admin = User.objects.create_user(username="verwaltung", email="verwaltung@example.test")
        self.context = Membership.objects.create(user=self.admin, organization=self.org,
                                                  role="organization_admin")
        member = User.objects.create_user(username="mitglied", email="mitglied@example.test")
        self.member = Membership.objects.create(user=member, organization=self.org, role="member")
        self.client.force_login(self.admin)
        session = self.client.session
        session["context_id"] = str(self.context.pk)
        session.save()

    def create(self, **kwargs):
        return AccessGrant.objects.create(
            organization=self.org, membership=self.member,
            resource_kind="organization", resource_id=self.org.pk,
            actions=["read", "review", "export"], reason="Synthetische Zuweisung", **kwargs,
        )

    def row(self, response, grant):
        contents = response.content.decode()
        return contents.split(f'id="grant-position-{grant.pk}"', 1)[1].split("</li>", 1)[0]

    def test_recorded_validity_is_not_an_assertion_of_effective_access(self):
        now = timezone.now() + timedelta(seconds=30)
        indefinite = self.create()
        future = self.create(expires_at=now+timedelta(days=1))
        boundary = self.create(expires_at=now)
        past = self.create(expires_at=now-timedelta(days=1))
        revoked = self.create(expires_at=now+timedelta(days=1), revoked_at=now-timedelta(hours=1))
        with patch("core.access_views.timezone.now", return_value=now), timezone.override("Europe/Berlin"):
            response = self.client.get(reverse("grants"))
            expected_time = timezone.localtime(now).strftime("%d.%m.%Y, %H:%M")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Ob eine Person tatsächlich zugreifen kann")
        for grant, status in (
            (indefinite, "Nicht entzogen"), (future, "Nicht entzogen"),
            (boundary, "Abgelaufen"), (past, "Abgelaufen"), (revoked, "Entzogen"),
        ):
            row = self.row(response, grant)
            self.assertRegex(row, rf'<span class="bm-task-status [^"]+">\s*{status}\s*</span>')
            self.assertIn("Lesen, Prüfen, Exportieren", row)
            self.assertIn(f"Körperschaft / {self.org.pk}", row)
            self.assertNotRegex(row, r">\s*Aktiv\s*</span>")
            if grant.revoked_at:
                self.assertIn("Entzogen am", row)
                self.assertNotIn(f'id="grant-revoke-{grant.pk}"', row)
            else:
                self.assertIn(f'action="{reverse("revoke_grant", args=[grant.pk])}"', row)
                self.assertIn(f'aria-labelledby="grant-revoke-{grant.pk} grant-person-{grant.pk} grant-position-{grant.pk}"', row)
                self.assertIn('name="csrfmiddlewaretoken"', row)
        self.assertIn("Keine Befristung hinterlegt", self.row(response, indefinite))
        self.assertIn(expected_time + " Uhr", self.row(response, boundary))
        for grant in (indefinite, future, boundary, past, revoked):
            grant.refresh_from_db()
            self.assertEqual(grant.actions, ["read", "review", "export"])
        self.assertEqual(AccessGrant.objects.count(), 5)

    def test_form_displays_clear_labels_but_retains_existing_action_values(self):
        response = self.client.get(reverse("grants"))
        self.assertContains(response, "Keine Einzelrechte vergeben")
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        self.assertEqual(list(response.context["form"].fields["actions"].choices), [
            ("read", "Lesen"), ("edit", "Bearbeiten"), ("review", "Prüfen"),
            ("release", "Freigeben"), ("publish", "Veröffentlichen"),
            ("export", "Exportieren"), ("delegate", "Delegieren"),
        ])
        for value in ("read", "edit", "review", "release", "publish", "export", "delegate"):
            self.assertContains(response, f'value="{value}"')
