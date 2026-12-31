import csv
import io
import os
import re
from datetime import timedelta
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from .imports import HEADERS, IMPORT_FIELDS, PREVIEW_VALIDITY, digest
from .models import (
    AuditEvent, ImportBatch, Invitation, InvitationDispatch, Membership,
    Organization, PersonProfile, RegistryRecord, User,
)


class ImportPreviewUITests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Fiktive Gemeinde", kind="municipality")
        self.user = User.objects.create_user(username="import-test-admin", email="import-admin@example.invalid")
        self.context = Membership.objects.create(
            organization=self.org, user=self.user, role="organization_admin"
        )
        self.client = Client(enforce_csrf_checks=True)
        self.client.force_login(self.user)
        session = self.client.session
        session["context_id"] = str(self.context.pk)
        session.save()
        self.route = reverse("imports")

    def post(self, url, data, **kwargs):
        page = self.client.get(url)
        self.assertEqual(page.status_code, 200)
        token = re.search(r\'name="csrfmiddlewaretoken" value="([^"]+)"\', page.content.decode())
        # An applied preview intentionally omits the confirmation form; use
        # the ordinary upload form token for the idempotent retry.
        if token is None:
            token = re.search(r\'name="csrfmiddlewaretoken" value="([^"]+)"\', self.client.get(self.route).content.decode())
        self.assertIsNotNone(token)
        return self.client.post(url, {**data, "csrfmiddlewaretoken": token.group(1)}, **kwargs)

    def upload(self, kind, source):
        response = self.post(self.route, {
            "kind": kind, "file": SimpleUploadedFile("test.csv", source.encode("utf-8")),
        })
        self.assertEqual(response.status_code, 302)
        page = self.client.get(response.url)
        self.assertEqual(page.status_code, 200)
        return response.url, page, page.context["batch"]

    def test_all_upload_types_have_precise_labels_and_effects(self):
        fixtures = (
            ("registry", "kind,name,starts_on,ends_on,details\ncommittee,Rat Müller,,,\n",
             "registry", "Gremien und Stammdaten", "Rat Müller", "Stammdatenart"),
            ("people", "name,email,function,faction\nPerson Ä,,,\n",
             "people", "Personenprofile", "Person Ä", "Funktion"),
            ("more_rubin_people", "Vorname;Nachname;E-Mail\nTest;Übersicht;\n",
             "people", "Personenprofile", "Test Übersicht", "Fraktion"),
            ("accounts", "email,role,starts_at,ends_at\ninvite@example.invalid,member,2026-01-01T00:00:00+00:00,\n",
             "accounts", "Konten/Rollen als Einladungen", "invite@example.invalid", "Rollenbeginn"),
        )
        for choice, source, kind, label, identity, field in fixtures:
            with self.subTest(choice=choice):
                url, page, batch = self.upload(choice, source)
                self.assertEqual(batch.kind, kind)
                self.assertEqual(batch.digest, digest(batch.rows))
                self.assertContains(page, f"Vorschau: {label}")
                self.assertContains(page, f"Datensatz 1 · Prüfzeile 2: {identity}")
                self.assertContains(page, f"<dt>{field}</dt>", html=True)
                self.assertContains(page, "Nicht angegeben")
                self.assertContains(page, "Vorschau gültig bis")
                self.assertContains(page, "Andere CSV-Datei auswählen")
                self.assertContains(page, 'name="confirm" value="yes" required')
                self.assertContains(page, "starts_on")  # technical CSV help remains available
                if kind == "accounts":
                    self.assertContains(page, "Einladungen sollen erstellt und ihr Versand beauftragt werden")
                else:
                    self.assertContains(page, "Dabei werden keine Einladungen erstellt.")
                # Leaving the preview via GET does not trigger or erase it.
                self.assertContains(self.client.get(self.route), "CSV-Datei auswählen")
                batch.refresh_from_db()
                self.assertIsNone(batch.applied_at)
                self.assertEqual(InvitationDispatch.objects.count(), 0)
                self.assertEqual(len(mail.outbox), 0)
                self.assertContains(self.post(url, {}), "Vorschau ausdrücklich bestätigen.")
                with patch.dict(os.environ, {"DATA_ENCRYPTION_KEY": Fernet.generate_key().decode()}):
                    self.assertEqual(self.post(url, {"confirm": "yes"}).status_code, 302)
                    applied = self.client.get(url)
                    self.assertContains(applied, "Übernommen am")
                    self.assertContains(applied, "Neue CSV-Datei auswählen")
                    self.assertNotContains(applied, 'name="confirm"')
                    self.assertNotContains(applied, "Vorschau gültig bis")
                    if kind == "accounts":
                        self.assertContains(applied, "Versand wurde über die verschlüsselte Warteschlange beauftragt")
                        self.assertEqual(Invitation.objects.count(), 1)
                        self.assertEqual(InvitationDispatch.objects.count(), 1)
                    else:
                        self.assertContains(applied, "Durch diesen Import wurden keine Einladungen erstellt.")
                    self.assertEqual(self.post(url, {"confirm": "yes"}).status_code, 302)
                self.assertEqual(AuditEvent.objects.filter(action="import.applied", object_id=str(batch.pk)).count(), 1)
                self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(RegistryRecord.objects.count(), 1)
        self.assertEqual(PersonProfile.objects.count(), 2)
        self.assertEqual(Invitation.objects.count(), 1)
        self.assertEqual(InvitationDispatch.objects.count(), 1)

    def test_large_preview_field_order_and_validation_line(self):
        stream = io.StringIO()
        csv_writer = csv.writer(stream)
        csv_writer.writerow(["details", "ends_on", "name", "starts_on", "kind"])
        for i in range(1, 201):
            csv_writer.writerow(["Mehrzeilig\n& vollständig" if i == 2 else "", "",
                                 f"Fiktiver Datensatz {i:03}", "", "committee"])
        url, page, batch = self.upload("registry", stream.getvalue())
        self.assertEqual(HEADERS["registry"], set(IMPORT_FIELDS["registry"]))
        self.assertEqual(len(page.context["preview"]["rows"]), 200)
        self.assertContains(page, "Datensatz 200 · Prüfzeile 201: Fiktiver Datensatz 200")
        self.assertEqual([x[0] for x in page.context["preview"]["rows"][1]["fields"]],
                         ["Stammdatenart", "Bezeichnung", "Gültig ab", "Gültig bis", "Beschreibung"])
        self.assertEqual(page.context["preview"]["rows"][1]["fields"][-1][1], "Mehrzeilig\n& vollständig")
        self.assertEqual(RegistryRecord.objects.count(), 0)
        RegistryRecord.objects.create(organization=self.org, kind="committee", name="Fiktiver Datensatz 002")
        failure = self.post(url, {"confirm": "yes"})
        self.assertContains(failure, "Zeile 3: Stammdatendublette")
        self.assertContains(failure, "Datensatz 2 · Prüfzeile 3: Fiktiver Datensatz 002")
        self.assertEqual(RegistryRecord.objects.count(), 1)
        batch.refresh_from_db()
        self.assertIsNone(batch.applied_at)

    def test_expiry_matches_existing_apply_boundary_and_applied_history(self):
        url, _, batch = self.upload("registry", "kind,name,starts_on,ends_on,details\ncommittee,Fristtest,,,\n")
        now = timezone.now()
        ImportBatch.objects.filter(pk=batch.pk).update(created_at=now - PREVIEW_VALIDITY)
        with patch("core.imports.timezone.now", return_value=now):
            self.assertContains(self.client.get(url), "Vorschau gültig bis")
            self.assertNotContains(self.client.get(url), "Diese Vorschau ist abgelaufen")
        with patch("core.imports.timezone.now", return_value=now + timedelta(seconds=1)):
            self.assertContains(self.client.get(url), "Diese Vorschau ist abgelaufen")
            self.assertContains(self.post(url, {"confirm": "yes"}), "Importvorschau abgelaufen oder verändert.")
            self.assertEqual(RegistryRecord.objects.count(), 0)
        with patch("core.imports.timezone.now", return_value=now):
            self.assertEqual(self.post(url, {"confirm": "yes"}).status_code, 302)
        with patch("core.imports.timezone.now", return_value=now + timedelta(days=2)):
            self.assertContains(self.client.get(url), "Übernommen am")
            self.assertNotContains(self.client.get(url), "Diese Vorschau ist abgelaufen")
            self.assertEqual(RegistryRecord.objects.count(), 1)
