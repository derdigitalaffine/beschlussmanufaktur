"""Private online note version and error-view regressions. Offline transport unchanged."""
from contextlib import contextmanager
from pathlib import Path
from runpy import run_path
from types import ModuleType
from unittest.mock import patch

from django.conf import settings

from django.core.exceptions import ValidationError
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from . import member_views
from .models import (
    ExchangeState, Meeting, Membership, Organization, PersonalNote,
    RegistryRecord, User, WorkspaceEntry,
)


class PersonalNoteConflictTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Beispielgemeinde", kind="municipality")
        self.user = User.objects.create_user(username="notiz", email="note@example.invalid")
        self.context = Membership.objects.create(user=self.user, organization=self.org, role="clerk")
        self.committee = RegistryRecord.objects.create(organization=self.org, kind="committee", name="Rat")
        self.now = timezone.now()

    def meeting(self):
        return Meeting.objects.create(
            organization=self.org, committee=self.committee, title="Synthetische Sitzung",
            starts_at=self.now, ends_at=self.now + timezone.timedelta(hours=1),
            location="Rathaus", chair=self.user, scribe=self.user, created_by=self.user,
            state="approved", leading_server="internal",
            permission_snapshot={str(self.context.pk): ["read", "private"]},
        )

    def browser(self, user=None, context=None):
        client = Client(enforce_csrf_checks=True)
        client.force_login(user or self.user)
        session = client.session
        session["context_id"] = str((context or self.context).pk)
        session.save()
        return client

    @contextmanager
    def server_role(self, role):
        # Production routes are selected at import time; use a fresh, role-specific
        # URLconf without altering the suite's normal internal routes.
        with override_settings(SERVER_ROLE=role):
            role_urls = ModuleType(f"note_{role}_test_urls")
            role_urls.urlpatterns = run_path(str(Path(__file__).resolve().parents[1] / "config" / "urls.py"))["urlpatterns"]
            with self.settings(ROOT_URLCONF=role_urls):
                yield

    def post(self, client, url, version, markdown):
        return client.post(url, {
            "version": version, "markdown": markdown,
            "csrfmiddlewaretoken": client.cookies[settings.CSRF_COOKIE_NAME].value,
        })

    def assert_current(self, response, version, current, pending, status=409):
        self.assertEqual(response.status_code, status)
        self.assertEqual(response.context["version"], version)
        self.assertEqual(response.context["text"], current)
        self.assertEqual(response.context["pending"], pending)
        self.assertContains(response, 'name="version" type="hidden" value="%s"' % version, status_code=status)
        self.assertContains(response, 'name="markdown"', count=1, status_code=status)
        self.assertContains(response, 'id="pending-text" rows="8" readonly aria-describedby="pending-help"', status_code=status)
        self.assertContains(response, 'Nicht gespeicherter Notiztext', status_code=status)
        self.assertContains(response, 'Gespeicherte Darstellung', status_code=status)
        self.assertEqual(str(response.context["preview"]), "<p>%s</p>" % current)

    def test_create_update_and_interleaved_conflicts_keep_current_note(self):
        for role in ("internal", "protected"):
            with self.server_role(role):
                if role == "protected":
                    ExchangeState.objects.get_or_create(channel="protected", defaults={
                        "revision": 1, "received_at": timezone.now(),
                    })
                for case in ("create", "update", "interleave"):
                    with self.subTest(role=role, case=case):
                        meeting = self.meeting()
                        url = reverse("personal_note", args=[meeting.pk])
                        first, second = self.browser(), self.browser()
                        initial = 0 if case == "create" else 1
                        if initial:
                            PersonalNote.objects.create(owner=self.user, context=self.context, meeting=meeting,
                                                        markdown="ALT", version=initial)
                        self.assertEqual(first.get(url).context["version"], initial)
                        self.assertEqual(second.get(url).context["version"], initial)
                        if case == "interleave":
                            original = member_views.save_note

                            def save_after_other(*args, **kwargs):
                                PersonalNote.objects.filter(owner=self.user, context=self.context, meeting=meeting).update(
                                    markdown="NEU", version=2,
                                )
                                return original(*args, **kwargs)

                            with patch("core.member_views.save_note", side_effect=save_after_other):
                                response = self.post(first, url, initial, "LOKAL")
                        else:
                            self.assertEqual(self.post(second, url, initial, "NEU").status_code, 302)
                            response = self.post(first, url, initial, "LOKAL")
                        self.assert_current(response, initial + 1, "NEU", "LOKAL")
                        stored = PersonalNote.objects.get(owner=self.user, context=self.context, meeting=meeting)
                        self.assertEqual(stored.markdown, "NEU")
                        self.assertEqual(self.post(first, url, response.context["version"], response.context["text"]).status_code, 302)
                        stored.refresh_from_db()
                        self.assertEqual(stored.markdown, "NEU")
                        self.assertEqual(self.post(first, url, stored.version, "NEU und LOKAL").status_code, 302)
                        stored.refresh_from_db()
                        self.assertEqual(stored.markdown, "NEU und LOKAL")
                        self.assertNotContains(first.get(url), 'id="pending-text"')

    def test_empty_conflict_and_invalid_version_are_not_resubmitted(self):
        meeting = self.meeting()
        url = reverse("personal_note", args=[meeting.pk])
        c = self.browser()
        PersonalNote.objects.create(owner=self.user, context=self.context, meeting=meeting, markdown="NEU", version=2)
        c.get(url)
        self.assert_current(self.post(c, url, 1, ""), 2, "NEU", "")
        result = self.post(c, url, "ungueltig", "<script>lokal</script>")
        self.assert_current(result, 2, "NEU", "<script>lokal</script>", status=400)
        self.assertNotContains(result, "<script>lokal</script>", status_code=400)
        stored = PersonalNote.objects.get(owner=self.user, context=self.context, meeting=meeting)
        self.assertEqual((stored.version, stored.markdown), (2, "NEU"))

    def test_revocation_in_error_path_denies_render_and_workspace_update(self):
        for role in ("internal", "protected"):
            with self.subTest(role=role), self.server_role(role):
                if role == "protected":
                    ExchangeState.objects.get_or_create(channel="protected", defaults={
                        "revision": 1, "received_at": timezone.now(),
                    })
                meeting = self.meeting()
                url = reverse("personal_note", args=[meeting.pk])
                client = self.browser()
                stored = PersonalNote.objects.create(owner=self.user, context=self.context, meeting=meeting,
                                                     markdown="PRIVATER BESTAND", version=1)
                self.assertEqual(client.get(url).status_code, 200)
                recent = WorkspaceEntry.objects.get(owner=self.user, context=self.context, kind="meeting", resource_id=meeting.pk)
                viewed_at = recent.viewed_at

                def revoke(*args, **kwargs):
                    Membership.objects.filter(pk=self.context.pk).update(revoked_at=timezone.now())
                    raise ValidationError("Stand geändert")

                with patch("core.member_views.save_note", side_effect=revoke):
                    response = self.post(client, url, 1, "PRIVATE EINGABE")
                self.assertNotContains(response, "PRIVATER BESTAND", status_code=403)
                self.assertNotContains(response, "PRIVATE EINGABE", status_code=403)
                recent.refresh_from_db()
                stored.refresh_from_db()
                self.assertEqual(recent.viewed_at, viewed_at)
                self.assertEqual((stored.version, stored.markdown), (1, "PRIVATER BESTAND"))
                Membership.objects.filter(pk=self.context.pk).update(revoked_at=None)

    def test_other_context_cannot_read_or_change_note(self):
        meeting = self.meeting()
        url = reverse("personal_note", args=[meeting.pk])
        stranger = User.objects.create_user(username="andere", email="other@example.invalid")
        other = Organization.objects.create(name="Andere Gemeinde", kind="municipality")
        ctx = Membership.objects.create(user=stranger, organization=other, role="clerk")
        stored = PersonalNote.objects.create(owner=self.user, context=self.context, meeting=meeting,
                                             markdown="PRIVATER BESTAND", version=1)
        client = self.browser(stranger, ctx)
        self.assertNotContains(client.get(url), "PRIVATER BESTAND", status_code=403)
        # Supply a genuine CSRF token from an authorized page of the stranger's context.
        own_committee = RegistryRecord.objects.create(organization=other, kind="committee", name="Anderer Rat")
        own_meeting = Meeting.objects.create(
            organization=other, committee=own_committee, title="Andere Sitzung",
            starts_at=self.now, ends_at=self.now + timezone.timedelta(hours=1),
            location="Rathaus", chair=stranger, scribe=stranger, created_by=stranger,
            state="approved", leading_server="internal",
        )
        self.assertEqual(client.get(reverse("personal_note", args=[own_meeting.pk])).status_code, 200)
        self.assertNotContains(self.post(client, url, 1, "ANDERE EINGABE"), "PRIVATER BESTAND", status_code=403)
        stored.refresh_from_db()
        self.assertEqual((stored.version, stored.markdown), (1, "PRIVATER BESTAND"))
