from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.urls import resolve


@override_settings(SERVER_ROLE="internal")
class MinutesUITests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.scribe_id = uuid4()
        self.meeting = SimpleNamespace(
            pk=uuid4(), title="Ratssitzung", version=8, state="finished",
            scribe_id=self.scribe_id, chair_id=uuid4(),
        )
        self.context = SimpleNamespace(
            organization=SimpleNamespace(name="Musterstadt"),
            role="clerk", get_role_display=lambda: "Sitzungsdienst",
        )

    def render_minutes(self, minutes=None, **changes):
        request = self.factory.get("/sitzungen/" + str(self.meeting.pk) + "/niederschrift/")
        request.resolver_match = resolve(request.path)
        request.user = SimpleNamespace(
            is_authenticated=True, username="scribe", pk=self.scribe_id,
            advanced_mode=False,
        )
        request.session = {}
        request._messages = []
        variables = {
            "context": self.context, "obj": self.meeting,
            "minutes": minutes, "editable": True, "can_publish": True,
            "can_export": True, "chosen": None, "error": None,
            "shown": {"kind": "result", "markdown": "Öffentliche Beschlüsse im Sitzungsjournal",
                      "public_markdown": "Freigabefassung"},
            "preview": "Öffentliche Beschlüsse im Sitzungsjournal",
            "versions": [], "corrections": [],
        }
        variables.update(changes)
        with patch("core.shell.active_context", return_value=self.context):
            return render_to_string("minutes.html", variables, request=request)

    def test_approved_minutes_separate_publication_and_correction(self):
        minutes = SimpleNamespace(version=4, state="approved", published_version=None,
                                  ui_status="Durch Vorsitz geprüft", ui_tone="success")
        html = self.render_minutes(minutes)
        for text in ("Niederschrift", "Fassung 4", "Nicht veröffentlicht",
                     "Geprüfte öffentliche Fassung veröffentlichen",
                     "Begründete Berichtigungsfassung eröffnen",
                     "Fassungen und Prüfungen", "Prüf- und Veröffentlichungsweg"):
            self.assertIn(text, html)
        self.assertNotIn('value="withdraw"', html)
        self.assertIn('name="version"', html)
        self.assertIn('name="csrfmiddlewaretoken"', html)

    def test_non_publisher_sees_no_publication_action(self):
        minutes = SimpleNamespace(version=3, state="approved", published_version=3,
                                  ui_status="Durch Vorsitz geprüft", ui_tone="success")
        html = self.render_minutes(minutes, editable=False, can_publish=False,
                                   can_export=False)
        self.assertIn("Öffentliche Fassung 3 bereitgestellt", html)
        self.assertNotIn('value="publish"', html)
        self.assertNotIn('value="withdraw"', html)
        self.assertNotIn('name="version"', html)

    def test_section_jumps_only_point_to_rendered_headings(self):
        minutes = SimpleNamespace(version=4, state="approved", published_version=3,
                                  ui_status="Durch Vorsitz geprüft", ui_tone="success")
        versions = [minutes_as_archive(3)]
        current = self.render_minutes(minutes, versions=versions)
        read_only = self.render_minutes(minutes, editable=False, can_export=False, versions=versions)
        archive = self.render_minutes(minutes, chosen=SimpleNamespace(version=3), versions=versions)
        missing = self.render_minutes(minutes, archive_unavailable=True, versions=versions)
        for html in (current, read_only, archive, missing):
            self.assertIn('aria-label="Abschnitte der Niederschrift"', html)
            self.assertIn('href="#minutes-versions-title"', html)
            self.assertIn('id="minutes-versions-title" tabindex="-1"', html)
        self.assertIn('href="#minutes-text-title">Gespeicherten Text lesen', current)
        self.assertIn('id="minutes-text-title" tabindex="-1"', current)
        self.assertEqual(read_only.count('href="#minutes-text-title"'), 1)
        self.assertEqual(archive.count('href="#minutes-text-title"'), 1)
        self.assertNotIn('href="#minutes-text-title"', missing)
        self.assertNotIn('href="#minutes-editor-title"', archive)
        self.assertNotIn('href="#minutes-progress-title"', archive)
        self.assertNotIn('href="#minutes-progress-title"', missing)
        self.assertNotIn('aria-label="Abschnitte der Niederschrift"', self.render_minutes(None))

    def test_only_finished_meeting_can_offer_create_action(self):
        html = self.render_minutes(None)
        self.assertIn("Noch keine Niederschrift angelegt", html)
        self.assertIn('value="create"', html)
        self.meeting.state = "live"
        html = self.render_minutes(None)
        self.assertNotIn('value="create"', html)

    def test_archived_version_remains_read_only_and_does_not_show_current_workflow(self):
        minutes = SimpleNamespace(version=4, state="approved", published_version=4,
                                  ui_status="Durch Vorsitz geprüft", ui_tone="success")
        chosen = SimpleNamespace(version=2, snapshot={"state": "draft"})
        html = self.render_minutes(minutes, chosen=chosen, editable=True, versions=[
            minutes_as_archive(4), minutes_as_archive(2),
        ])
        self.assertIn("<title>Niederschrift · Archivfassung 2", html)
        self.assertIn("Archivfassung 2 · nur lesen", html)
        self.assertIn("Aktuelle Fassung: 4", html)
        self.assertIn('aria-current="page">Fassung 2 · Wird angezeigt', html)
        self.assertNotIn('href="?version=2#minutes-text-title"', html)
        self.assertIn('href="?version=4#minutes-text-title">Fassung 4 lesen', html)
        self.assertIn("Archivtext lesen", html)
        self.assertIn("Zur aktuellen Fassung zurückkehren", html)
        self.assertIn("/niederschrift/2/pdf/", html)
        self.assertIn('aria-label="PDF herunterladen: Fassung 2"', html)
        self.assertNotIn("Öffentliche Fassung 4 bereitgestellt", html)
        self.assertNotIn("Prüf- und Veröffentlichungsweg", html)
        self.assertNotIn('name="version"', html)
        self.assertNotIn('value="publish"', html)

    def test_archive_roundtrip_targets_the_selected_version_not_the_first_row(self):
        minutes = SimpleNamespace(version=4, state="approved", published_version=4,
                                  ui_status="Durch Vorsitz geprüft", ui_tone="success")
        versions = [minutes_as_archive(4), minutes_as_archive(3), minutes_as_archive(2)]
        active = self.render_minutes(minutes, versions=versions)
        for version in (3, 2):
            self.assertIn(f'id="minutes-version-open-{version}" href="?version={version}#minutes-text-title"', active)
            archive = self.render_minutes(minutes, chosen=SimpleNamespace(version=version, snapshot={}),
                                          editable=False, can_export=False, versions=versions)
            self.assertIn(f'#minutes-version-open-{version}">Zur Fassung {version} in der Liste', archive)
            self.assertNotIn('#minutes-version-open-4">Zur Fassung', archive)
            self.assertNotIn('PDF herunterladen:', archive)
        missing = self.render_minutes(minutes, archive_unavailable=True, editable=False, versions=versions)
        self.assertNotIn('in der Liste</a>', missing)


def minutes_as_archive(version):
    return SimpleNamespace(
        version=version, snapshot={"state": "draft"}, ui_status="Entwurf", ui_tone="attention",
        actor=SimpleNamespace(email="archiv@example.invalid"),
    )
