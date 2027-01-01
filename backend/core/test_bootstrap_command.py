from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from .models import AuditEvent, Membership, Organization, RegistryRecord, SampleBundle, SystemOperator, User


@override_settings(SERVER_ROLE="internal")
class BootstrapCommandValidationTests(TestCase):
    # Synthetic test-only input; never use real account credentials.
    email = "fixture-bootstrap@example.invalid"
    password = "Synthetic-Test-Only-49281?"
    models = (User, Organization, Membership, SystemOperator, SampleBundle, RegistryRecord, AuditEvent)

    def invoke(self, inputs, passwords):
        output = StringIO()
        with patch("builtins.input", side_effect=inputs), patch(
            "core.management.commands.bootstrap.getpass", side_effect=passwords
        ):
            call_command("bootstrap", stdout=output, stderr=output)
        self.assertNotIn(self.password, output.getvalue())
        return output.getvalue()

    def counts(self):
        return tuple(model.objects.count() for model in self.models)

    def assert_rejected(self, inputs, passwords, message):
        before = self.counts()
        with self.assertRaises(CommandError) as error:
            self.invoke(inputs, passwords)
        self.assertIn(message, str(error.exception))
        self.assertNotIn(self.password, str(error.exception))
        self.assertEqual(self.counts(), before)

    def test_abort_at_each_input_leaves_installation_unchanged(self):
        for error in (EOFError, KeyboardInterrupt):
            for inputs, passwords in (
                ([error()], []),
                ([self.email, error()], []),
                ([self.email, "Testverwaltung"], [error()]),
                ([self.email, "Testverwaltung"], [self.password, error()]),
            ):
                with self.subTest(error=error.__name__, inputs=len(inputs), passwords=len(passwords)):
                    self.assert_rejected(inputs, passwords, "Einrichtung abgebrochen")

    def test_invalid_organization_and_existing_password_checks_do_not_write(self):
        valid = [self.password, self.password]
        self.assert_rejected([self.email, "X" * 201], valid, "Name des Verwaltungsverbunds:")
        self.assert_rejected([self.email, "   "], valid, "Bezeichnung fehlt")
        self.assert_rejected([self.email, "Testverwaltung"], [self.password, "different"], "Passwörter stimmen nicht")
        self.assert_rejected([self.email, "Testverwaltung"], ["short", "short"], "12")

    def test_valid_organization_at_limit_keeps_existing_bootstrap_behavior(self):
        name = "Testverwaltung " + "X" * (200 - len("Testverwaltung "))
        message = self.invoke([self.email, name], [self.password, self.password])
        self.assertIn("Einrichtung abgeschlossen", message)
        user = User.objects.get(email=self.email)
        org = Organization.objects.get(kind=Organization.Kind.ADMINISTRATION)
        self.assertEqual(org.name, name)
        membership = Membership.objects.get(organization=org, user=user)
        self.assertEqual(membership.role, Membership.Role.ORGANIZATION_ADMIN)
        self.assertEqual(user.last_context_id, membership.pk)
        self.assertTrue(user.check_password(self.password))
        self.assertTrue(SystemOperator.objects.filter(user=user).exists())
        self.assertTrue(SampleBundle.objects.filter(parent=org).exists())
        self.assertTrue(AuditEvent.objects.filter(action="installation.bootstrapped", object_id=str(org.pk)).exists())

        # Repeated operator command must stop before requesting any input.
        self.assert_rejected([], [], "Bereits eingerichtet")
