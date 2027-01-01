"""The actual detail GET does not load large archived texts or N+1 authors."""
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils.html import escape

from .models import Membership, Organization, Template, TemplateKind, TemplateVersion, User
from .templates_service import archive


@override_settings(SERVER_ROLE="internal")
class TemplateVersionProjectionTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Fiktive Gemeinde", kind="municipality")
        self.user = User.objects.create_user(username="synthetic-detail-owner", email="detail-owner@example.invalid")
        self.context = Membership.objects.create(user=self.user, organization=self.org, role="author")
        kind = TemplateKind.objects.create(organization=self.org, name="Fiktive Vorlagenart")
        self.obj = Template.objects.create(
            organization=self.org, kind=kind, author=self.user,
            subject="Fiktive Beschlussvorlage", markdown="Aktueller fiktiver Text",
            public_markdown="", version=25,
        )
        self.client.force_login(self.user)
        session = self.client.session
        session["context_id"] = str(self.context.pk)
        session.save()
        self.url = reverse("template_detail", args=[self.obj.pk])
        self.assertEqual(self.client.get(self.url).status_code, 200)  # Existing recent item is warm.

    def make_archive(self, number):
        author = User.objects.create_user(
            username=f"synthetic-archive-{number}", email=f"archive-{number}@example.invalid",
            first_name="Fiktiver" if number % 2 == 0 else "",
            last_name=f"Archivautor {number:02d}" if number % 2 == 0 else "",
        )
        # Exercise the existing archive service using historical values; the
        # actual current version remains 25 and is not saved from this object.
        historical = Template.objects.get(pk=self.obj.pk)
        historical.version = number
        historical.markdown = f"FIKTIVER ARCHIVINHALT {number} " + "x" * 99950
        historical.public_markdown = f"FIKTIVER ÖFFENTLICHER ARCHIVTEXT {number} " + "y" * 99950
        return archive(historical, author, f"Fiktive Begründung {number:02d}")

    def get_detail(self, expected):
        with CaptureQueriesContext(connection) as captured:
            response = self.client.get(self.url)
            self.assertEqual(response.status_code, 200)
        queries = [
            q["sql"] for q in captured.captured_queries
            if q["sql"].lstrip().upper().startswith("SELECT")
        ]
        rows = list(response.context["versions"])
        self.assertEqual([row.pk for row in rows], [row.pk for row in reversed(expected)])
        archive_queries = [sql for sql in queries if TemplateVersion._meta.db_table.lower() in sql.lower()]
        self.assertEqual(len(archive_queries), 1, archive_queries)
        projection = archive_queries[0].upper().split(" FROM ", 1)[0].lower()
        for field in ("version", "reason", "created_at", "author_id", "template_id",
                      "first_name", "last_name", "email"):
            self.assertIn(f'"{field}"', projection)
        for field in ("snapshot", "digest", "password", "last_login", "username", "last_context_id"):
            self.assertNotIn(f'"{field}"', projection)
        for row, original in zip(rows, reversed(expected)):
            self.assertEqual(row.get_deferred_fields(), {"snapshot", "digest"})
            self.assertEqual(row.author_id, original.author_id)
            self.assertEqual(row.version, original.version)
            self.assertEqual(row.reason, original.reason)
            self.assertEqual(row.created_at, original.created_at)
            name = original.author.get_full_name() or original.author.email
            self.assertContains(response, f"Version {original.version} vergleichen", count=1)
            link = reverse("template_compare", args=[self.obj.pk, original.version])
            self.assertContains(response, f'href="{link}"', count=1)
            self.assertContains(response, escape(original.reason), count=1)
            self.assertContains(response, escape(name), count=1)
        self.assertNotContains(response, "FIKTIVER ARCHIVINHALT")
        self.assertNotContains(response, "FIKTIVER ÖFFENTLICHER ARCHIVTEXT")
        self.assertContains(response, "Aktueller fiktiver Text")
        return len(queries)

    def test_metadata_only_archive_list_has_constant_queries(self):
        expected = []
        baseline = None
        for count in (0, 1, 24):
            with self.subTest(count=count):
                while len(expected) < count:
                    expected.append(self.make_archive(len(expected) + 1))
                queries = self.get_detail(expected)
                if baseline is None:
                    baseline = queries
                self.assertEqual(queries, baseline)
        self.obj.refresh_from_db()
        self.assertEqual(self.obj.version, 25)
        self.assertEqual(self.obj.markdown, "Aktueller fiktiver Text")
        for original in expected:
            stored = TemplateVersion.objects.get(pk=original.pk)
            self.assertEqual(stored.digest, original.digest)
            self.assertEqual(stored.snapshot, original.snapshot)

    def test_targeted_comparison_still_loads_full_immutable_archive(self):
        old = self.make_archive(1)
        self.get_detail([old])
        response = self.client.get(reverse("template_compare", args=[self.obj.pk, old.version]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, old.digest)
        self.assertContains(response, "FIKTIVER ARCHIVINHALT 1")
        old.refresh_from_db()
        self.assertEqual(old.snapshot["markdown"], response.context["older"].snapshot["markdown"])
