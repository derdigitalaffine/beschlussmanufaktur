"""Contract between the authenticated editor form, preview and version archive.

The complementary Chromium suite checks that the real editor JS submits the
original field values after a no-op mode change. Here the actual Django HTTP
views receive those values. No publication or real user data is involved.
"""
from copy import deepcopy
from html.parser import HTMLParser

from django.conf import settings
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from .models import Membership, Organization, Template, User
from .templates_service import render_markdown


INTERNAL_SOURCE = (
    "7. Erste Zeile\n8. Zweite Zeile\n\n"
    "##### Tiefer Abschnitt\n\n"
    "Interne Zeile mit zwei Leerzeichen  \nFortsetzung & **Fettdruck**\n\n"
    "[Interner Verweis](/vorlagen/)"
)
PUBLIC_SOURCE = (
    "##### Öffentliche Fassung\n\n"
    "Nur öffentliche Informationen & **separater Text**  \n"
    "Nächste Zeile\n\n[Hinweis](https://example.invalid)"
)


class EditorTextareas(HTMLParser):
    """Read the actual rendered source fields using HTML textarea semantics."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.values = {}
        self.current = None
        self.parts = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "textarea" and attributes.get("data-editor") == "true":
            self.current = attributes["name"]
            self.parts = []

    def handle_data(self, data):
        if self.current is not None:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == "textarea" and self.current is not None:
            # HTML parsing removes a single immediate newline after <textarea>.
            self.values[self.current] = "".join(self.parts).removeprefix("\n")
            self.current = None


@override_settings(SERVER_ROLE="internal")
class EditorSourceRoundtripTests(TestCase):
    def setUp(self):
        org = Organization.objects.create(name="Editor-Testgemeinde", kind="association")
        author = User.objects.create_user(username="editor-fixture", email="editor@example.invalid")
        context = Membership.objects.create(user=author, organization=org, role="author")
        self.client = Client(enforce_csrf_checks=True)
        self.client.force_login(author)
        session = self.client.session
        session["context_id"] = str(context.pk)
        session.save()

    def post_editor(self, url, data):
        return self.client.post(
            url,
            data,
            HTTP_X_CSRFTOKEN=self.client.cookies[settings.CSRF_COOKIE_NAME].value,
        )

    def assert_sources(self, obj, internal=INTERNAL_SOURCE, public=PUBLIC_SOURCE):
        obj.refresh_from_db()
        self.assertEqual(obj.markdown, internal)
        self.assertEqual(obj.public_markdown, public)
        self.assertEqual(obj.state, "draft")
        self.assertIsNone(obj.published_version)

    def editor_fields(self, response):
        self.assertEqual(response.status_code, 200)
        fields = EditorTextareas()
        fields.feed(response.content.decode(response.charset))
        self.assertEqual(set(fields.values), {"markdown", "public_markdown"})
        return fields.values

    def test_preview_and_noop_resave_preserve_both_sources_and_archive(self):
        new_url = reverse("template_new")
        self.assertEqual(self.client.get(new_url).status_code, 200)
        data = {
            "subject": "Fiktive Beschlussvorlage",
            "reference": "TEST-319",
            "classification": "internal",
            "kind": "default:Beschlussvorlage",
            "markdown": INTERNAL_SOURCE,
            "public_markdown": PUBLIC_SOURCE,
            "reason": "Erster Entwurf",
            "expected_version": 1,
        }
        created = self.post_editor(new_url, data)
        self.assertEqual(created.status_code, 302)
        obj = Template.objects.get()
        self.assertRedirects(created, reverse("template_detail", args=[obj.pk]),
                             fetch_redirect_response=False)
        self.assert_sources(obj)
        self.assertEqual(obj.version, 1)
        self.assertEqual(obj.versions.count(), 1)
        initial = obj.versions.get(version=1)
        old_snapshot = deepcopy(initial.snapshot)
        old_digest = initial.digest
        old_pk = initial.pk
        self.assertEqual(old_snapshot["markdown"], INTERNAL_SOURCE)
        self.assertEqual(old_snapshot["public_markdown"], PUBLIC_SOURCE)

        edit_url = f"/vorlagen/{obj.pk}/bearbeiten/"
        edit = self.client.get(edit_url)
        fields = self.editor_fields(edit)
        self.assertEqual(fields, {"markdown": INTERNAL_SOURCE, "public_markdown": PUBLIC_SOURCE})
        self.assertEqual(edit.context["form"]["expected_version"].value(), 1)
        for name, value in fields.items():
            with self.subTest(field=name):
                preview = self.post_editor("/vorlagen/vorschau/", {"markdown": value})
                self.assertEqual(preview.status_code, 200)
                self.assertEqual(preview.json()["html"], render_markdown(value))
                self.assertIn("<strong>", preview.json()["html"])
        self.assert_sources(obj)
        self.assertEqual(obj.version, 1)
        self.assertEqual(obj.versions.count(), 1)

        # These are the exact stored values delivered by the GET and the values
        # preserved by the no-op rich/editor browser test. The existing Django
        # CharField outer-whitespace normalization is not changed by this PR.
        submitted = {**data, **fields, "kind": edit.context["selection"],
                     "expected_version": edit.context["form"]["expected_version"].value(),
                     "reason": "Unveränderte Texte erneut gespeichert"}
        saved = self.post_editor(edit_url, submitted)
        self.assertRedirects(saved, reverse("template_detail", args=[obj.pk]),
                             fetch_redirect_response=False)
        self.assert_sources(obj)
        self.assertEqual(obj.version, 2)
        self.assertEqual(obj.versions.count(), 2)
        prior = obj.versions.get(version=1)
        current = obj.versions.get(version=2)
        self.assertEqual(prior.pk, old_pk)
        self.assertEqual(prior.snapshot, old_snapshot)
        self.assertEqual(prior.digest, old_digest)
        self.assertEqual(current.snapshot, old_snapshot)
        self.assertEqual(current.digest, old_digest)
        self.assertEqual(current.reason, submitted["reason"])
        self.assertEqual(self.editor_fields(self.client.get(edit_url)), fields)
        history = self.client.get(f"/vorlagen/{obj.pk}/version/1/")
        self.assertEqual(history.status_code, 200)
        self.assertTrue(history.context["text_available"])
        self.assertEqual(history.context["diff"], "")

        # An actually stale GET-derived form may not overwrite the newer archive.
        stale = self.post_editor(edit_url, {
            **submitted, "markdown": "Veralteter interner Text",
            "public_markdown": "Veraltete öffentliche Fassung",
        })
        self.assertContains(stale, "Zwischenzeitlich geändert")
        self.assertEqual(self.editor_fields(stale), {
            "markdown": "Veralteter interner Text",
            "public_markdown": "Veraltete öffentliche Fassung",
        })
        self.assert_sources(obj)
        self.assertEqual(obj.version, 2)
        self.assertEqual(obj.versions.count(), 2)
        self.assertEqual(obj.versions.get(version=1).snapshot, old_snapshot)
        self.assertEqual(obj.versions.get(version=2).digest, old_digest)
