from uuid import uuid4

from django.test import TestCase, override_settings
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import escape

from config.urls import urlpatterns as base_urlpatterns
from . import replica_views
from .models import ExchangeState, ExternalDocument, Membership, Organization, User


# Use the actual protected list view and named destinations in the normal
# isolated database suite. The separate real role process retains its own
# URLConf tests; this local test URLConf is not a production route change.
urlpatterns = [
    path("vorlagen/", replica_views.documents, name="replica_documents"),
    path("dokumente/<uuid:document_id>/", replica_views.document, name="replica_document"),
    *base_urlpatterns,
]


@override_settings(ROOT_URLCONF=__name__, SERVER_ROLE="protected")
class ReplicaDocumentSearchTests(TestCase):
    def setUp(self):
        org = Organization.objects.create(name="Synthetische Gemeinde", kind="municipality")
        user = User.objects.create_user(username="synthetic-document-reader", email="reader@example.invalid")
        self.context = Membership.objects.create(organization=org, user=user, role="member")
        ExchangeState.objects.create(channel="protected", revision=1, received_at=timezone.now())
        self.client.force_login(user)
        session = self.client.session
        session["context_id"] = str(self.context.pk)
        session.save()
        self.url = reverse("replica_documents")
        self.title = self.make("Schulweg", "2026/41", 7)
        self.both = self.make("Schulweg 2026/41", "2026/41", 8)
        self.special = self.make("Sitzungsort <Tal> & + %_", "AZ-9", 2)
        self.empty_number = self.make("Protokoll ohne Nummer", "", 4)
        self.hidden = self.make("Nicht bereitgestellte Mustervorlage", "2026/41", 9, readable=False)

    def make(self, title, number, version, readable=True):
        return ExternalDocument.objects.create(
            id=uuid4(), organization_id=self.context.organization_id,
            title=title, number=number, version=version, markdown="Synthetischer Text",
            permissions={str(self.context.pk): ["read"]} if readable else {},
        )

    def get(self, query, expected):
        response = self.client.get(self.url, {"q": query})
        self.assertEqual(response.status_code, 200)
        objects = response.context["objects"]
        self.assertEqual({obj.pk for obj in objects}, {obj.pk for obj in expected})
        self.assertEqual(len(objects), len(expected))
        self.assertEqual(response.context["query"], query[:200])
        self.assertContains(response, f'value="{escape(query[:200])}"')
        self.assertContains(response, 'maxlength="200"')
        # The input may echo the user-supplied term; it must not render a result card.
        self.assertNotContains(response, f"<h3>{self.hidden.title}</h3>", html=True)
        self.assertNotContains(response, "Fassung 9")
        self.assertNotContains(response, reverse("replica_document", args=[self.hidden.pk]))
        self.assertContains(response, f"{len(expected)} zugängliche Vorlage" + ("" if len(expected) == 1 else "n"))
        for obj in expected:
            url = reverse("replica_document", args=[obj.pk])
            self.assertContains(response, f'href="{url}"', count=1)
            label = f"Unterlagen öffnen: {obj.title}" + (f", {obj.number}" if obj.number else "") + f", Fassung {obj.version}"
            self.assertContains(response, f'aria-label="{escape(label)}"', count=1)
        return response

    def test_title_number_literal_empty_and_no_result(self):
        for query, expected in (
            ("Schulweg", [self.title, self.both]),
            ("2026/41", [self.title, self.both]),
            ("Schulweg 2026/41", [self.both]),
            ("AZ-9", [self.special]),
            ("<Tal> & + %_", [self.special]),
            ("%_", [self.special]),
            ("", [self.title, self.both, self.special, self.empty_number]),
            ("Nicht bereitgestellte Mustervorlage", []),
            ("so nicht vorhanden", []),
        ):
            with self.subTest(query=query):
                response = self.get(query, expected)
                if expected:
                    self.assertNotContains(response, "Keine passenden Vorlagen")
                else:
                    self.assertContains(response, "Keine passenden Vorlagen")
                self.assertContains(response, f'action="{self.url}#replica-results-title"')
                self.assertContains(response, f'href="{self.url}#replica-results-title"')
                self.assertContains(response, 'id="replica-results-title" tabindex="-1"')
                self.assertContains(response, "ux-replica-documents.css")

    def test_query_length_matches_input_contract(self):
        prefix = "A" * 100
        first = self.make(prefix + "B" + "C" * 99, "LANG-1", 1)
        second = self.make(prefix + "D", "LANG-2", 1)
        for query, expected in (
            (prefix, [first, second]),
            (prefix + "B", [first]),
            (first.title, [first]),
            (first.title + "X", [first]),
        ):
            with self.subTest(length=len(query)):
                self.get(query, expected)

    def test_equal_titles_have_number_and_version_context(self):
        a = self.make("Gleicher Titel", "2026/91", 3)
        b = self.make("Gleicher Titel", "2026/92", 3)
        c = self.make("Gleicher Titel", "2026/92", 4)
        response = self.get("Gleicher Titel", [a, b, c])
        self.assertContains(response, "<h3>Gleicher Titel</h3>", count=3, html=True)
