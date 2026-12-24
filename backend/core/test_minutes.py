import io
from pypdf import PdfReader
from docx import Document
from django.test import TestCase,override_settings
from django.core.exceptions import ValidationError,PermissionDenied
from .test_meetings import MeetingFixture
from .models import ExchangePolicy
from .minutes_service import create,change
from .exchange import snapshot
class MinutesTests(MeetingFixture,TestCase):
    def setUp(self):
        super().setUp();self.item();self.invite();self.meeting.refresh_from_db();self.meeting.state='finished';self.meeting.save();self.minutes=create(self.c,self.meeting.pk,self.meeting.version)
    def action(self,action,context=None,reason='',data=None):
        self.minutes.refresh_from_db();return change(context or self.c,self.minutes.pk,self.minutes.version,action,reason,data)
    def approve(self):self.action('scribe_check');self.action('chair_check',self.h)
    def test_order_and_separate_review(self):
        with self.assertRaises(PermissionDenied):self.action('chair_check',self.h)
        self.action('scribe_check')
        with self.assertRaises(PermissionDenied):self.action('chair_check')
        self.action('chair_check',self.h);self.minutes.refresh_from_db();self.assertEqual(self.minutes.state,'approved');self.assertEqual(self.minutes.versions.count(),3)
    def test_stale_change_preserved(self):
        old=self.minutes.version;self.action('save',data={'kind':'result','markdown':'neu','public_markdown':'öffentlich'})
        with self.assertRaises(ValidationError):change(self.c,self.minutes.pk,old,'save',data={'kind':'result','markdown':'stale','public_markdown':''})
        self.minutes.refresh_from_db();self.assertEqual(self.minutes.markdown,'neu')
    def test_member_cannot_modify(self):
        with self.assertRaises(PermissionDenied):self.action('save',self.m,data={'kind':'result','markdown':'x','public_markdown':'y'})
    def test_public_snapshot_separate_and_stable(self):
        ExchangePolicy.objects.create(organization=self.org,public_enabled=True)
        self.action('save',data={'kind':'course','markdown':'PRIVATE SECRET','public_markdown':'Freigegebene Fassung'});self.approve();self.action('publish',reason='Namen und Inhalt geprüft')
        data=snapshot('public');self.assertIn('Freigegebene Fassung',str(data));self.assertNotIn('PRIVATE SECRET',str(data))
        self.action('correct',reason='Einwendung zur Niederschrift');self.action('save',data={'kind':'course','markdown':'PRIVATE 2','public_markdown':'Ungeprüfter Entwurf'})
        self.assertNotIn('Ungeprüfter Entwurf',str(snapshot('public')))
    def test_withdraw_removes_projection(self):
        ExchangePolicy.objects.create(organization=self.org,public_enabled=True);self.approve();self.action('publish',reason='Geprüft');self.action('withdraw',reason='Berichtigung nötig');self.assertNotIn('minutes',str(snapshot('public')))
    def test_versions_immutable(self):
        v=self.minutes.versions.first()
        with self.assertRaises(ValidationError):v.save()
    def test_other_server_no_edit(self):
        with override_settings(SERVER_ROLE='protected'):
            self.meeting.permission_snapshot={str(self.c.pk):['protocol']};self.meeting.save()
            from .models import ExchangeState
            from django.utils import timezone
            ExchangeState.objects.create(channel='protected',revision=1,received_at=timezone.now())
            with self.assertRaises(ValidationError):self.action('scribe_check')
    def test_pages_and_export(self):
        self.assertContains(self.client.get(f'/sitzungen/{self.meeting.pk}/niederschrift/'),'Niederschrift')
        r=self.client.get(f'/sitzungen/{self.meeting.pk}/niederschrift/1/pdf/');self.assertEqual(r.status_code,200);self.assertTrue(r.content.startswith(b'%PDF'))
    def test_pdf_bookmarks_only_use_the_requested_archived_version(self):
        self.action("save", data={"kind": "result", "markdown": "# Archiviertes Ergebnis\n\nText der alten Fassung.",
                                  "public_markdown": ""})
        self.action("save", data={"kind": "result", "markdown": "# Neu und nicht Teil des Archivs\n\nAnderer Inhalt.",
                                  "public_markdown": ""})
        response = self.client.get(f"/sitzungen/{self.meeting.pk}/niederschrift/2/pdf/")
        self.assertEqual(response.status_code, 200)
        pdf = PdfReader(io.BytesIO(response.content))
        self.assertEqual([item.title for item in pdf.outline], ["Archiviertes Ergebnis"])
        self.assertNotIn("Neu und nicht Teil des Archivs", "\n".join(p.extract_text() for p in pdf.pages))

    def test_archive_table_break_retains_layout_and_version(self):
        def save(body):
            self.action("save", data={"kind":"result", "markdown":body, "public_markdown":""})
        old = (
            "## Belegung\n\n| Person | Funktion |\n| --- | --- |\n"
            "| MusterEins<br>MusterZwei | Vorsitz |\n"
            "| ProbeEins &lt;br&gt; ProbeZwei | Rat |\n"
            "| Folgezeile | Schriftführung |"
        )
        save(old)
        save("## Andere Fassung\n\nDanachBearbeitet.")
        url = f"/sitzungen/{self.meeting.pk}/niederschrift/2/"
        pdf_response = self.client.get(url+"pdf/")
        self.assertEqual(pdf_response.status_code, 200)
        pdf = PdfReader(io.BytesIO(pdf_response.content))
        plain = "\n".join(page.extract_text() for page in pdf.pages)
        self.assertNotIn("DanachBearbeitet", plain)
        self.assertIn("Folgezeile", plain)
        self.assertEqual([o.title for o in pdf.outline], ["Belegung"])
        self.assertEqual(pdf.root_object["/Lang"], "de-DE")

        docx_response = self.client.get(url+"docx/")
        self.assertEqual(docx_response.status_code, 200)
        table = Document(io.BytesIO(docx_response.content)).tables[0]
        self.assertEqual(table.cell(1,0).text,"MusterEins\nMusterZwei")
        self.assertEqual(table.cell(2,0).text,"ProbeEins <br> ProbeZwei")
        self.assertEqual(table.cell(3,0).text,"Folgezeile")

        layout = "\n".join(page.extract_text(extraction_mode="layout") for page in pdf.pages)
        self.assertRegex(layout, r"ProbeEins\s+<br>\s+ProbeZwei[^\n]*Rat")
        self.assertNotRegex(layout, r"MusterEins[^\n]*MusterZwei")
        self.assertRegex(layout, r"MusterEins[^\n]*\n[^\n]*MusterZwei")

    def test_archive_has_named_actions_and_historical_review_status(self):
        self.approve()
        url = f"/sitzungen/{self.meeting.pk}/niederschrift/"
        response = self.client.get(url, {"version": "2"})
        self.assertContains(response, 'aria-current="page">Fassung 2 · Wird angezeigt')
        self.assertNotContains(response, 'href="?version=2#minutes-text-title"')
        self.assertContains(response, 'href="?version=1#minutes-text-title">Fassung 1 lesen')
        self.assertContains(response, 'href="?version=3#minutes-text-title">Fassung 3 lesen')
        self.assertContains(response, ">Durch Schriftführung geprüft</span>")
        self.assertContains(response, ">Durch Vorsitz geprüft</span>")
        self.assertContains(response, ">Entwurf</span>")
        self.assertNotContains(response, "scribe_checked")
        self.assertContains(response, f'href="{url}2/pdf/" aria-label="PDF herunterladen: Fassung 2"')
        self.assertContains(response, f'href="{url}2/docx/" aria-label="Word herunterladen: Fassung 2"')
        self.assertContains(response, "Zur aktuellen Fassung zurückkehren", count=1)
        self.assertNotContains(response, 'name="version"')
        exported = self.client.get(f"{url}2/docx/")
        self.assertEqual(exported.status_code, 200)
        self.assertTrue(exported.content.startswith(b"PK"))

    @override_settings(SERVER_ROLE="protected")
    def test_archive_read_only_role_keeps_files_hidden_without_export_right(self):
        from django.utils import timezone
        from .models import ExchangeState

        ExchangeState.objects.create(channel="protected", revision=1, received_at=timezone.now())
        self.meeting.permission_snapshot = {str(self.m.pk): ["private"]}
        self.meeting.save(update_fields=["permission_snapshot"])
        self.client.force_login(self.member)
        session = self.client.session
        session["context_id"] = str(self.m.pk)
        session.save()
        url = f"/sitzungen/{self.meeting.pk}/niederschrift/"
        # The production URL configuration is selected once at import time.
        # Load fresh protected routes without mutating the internal test URLconf.
        from pathlib import Path
        from runpy import run_path
        from types import ModuleType

        protected_urls = ModuleType("minutes_protected_test_urls")
        protected_urls.urlpatterns = run_path(str(Path(__file__).resolve().parents[1] / "config" / "urls.py"))["urlpatterns"]
        with self.settings(ROOT_URLCONF=protected_urls):
            response = self.client.get(url)
            self.assertContains(response, "Fassung 1 lesen")
            self.assertNotContains(response, "PDF herunterladen")
            self.assertNotContains(response, "Word herunterladen")
            self.assertEqual(self.client.get(f"{url}1/pdf/").status_code, 403)

    def test_unavailable_archive_never_falls_back_to_current_text_or_actions(self):
        self.action("save", data={"kind": "result", "markdown": "AKTUELLER TEXT", "public_markdown": ""})
        self.minutes.refresh_from_db()
        url = f"/sitzungen/{self.meeting.pk}/niederschrift/"
        for query in ("version=", "version=%C2%B2", "version=123456789012345678901", "version=0",
                      "version=2147483648", "version=99999", "version=1&version=2"):
            with self.subTest(query=query):
                response = self.client.get(f"{url}?{query}")
                self.assertContains(response, "Archivfassung nicht verfügbar")
                self.assertContains(response, f'href="{url}">Aktuellen Stand öffnen')
                self.assertContains(response, 'href="?version=1#minutes-text-title"')
                self.assertNotContains(response, "AKTUELLER TEXT")
                self.assertNotContains(response, 'name="version"')
                self.assertNotContains(response, 'value="publish"')
        self.assertContains(self.client.get(url), "AKTUELLER TEXT")
        saved = self.client.get(url, {"version": "1"})
        self.assertContains(saved, "Archivfassung 1 · nur lesen")
        self.assertNotContains(saved, "AKTUELLER TEXT")
        self.assertNotContains(saved, 'name="version"')
        self.assertEqual(self.client.get(f"{url}99999/pdf/").status_code, 404)

    def test_stale_post_on_archive_query_preserves_input_and_does_not_change_version(self):
        url = f"/sitzungen/{self.meeting.pk}/niederschrift/"
        response = self.client.post(f"{url}?version=1", {"version": "0", "kind": "result",
                                    "action": "save", "markdown": "MEINE NICHT GESPEICHERTEN EINGABEN"})
        self.assertContains(response, "Änderung nicht übernommen.")
        self.assertContains(response, "MEINE NICHT GESPEICHERTEN EINGABEN")
        self.assertNotContains(response, "Archivfassung 1 · nur lesen")
        self.minutes.refresh_from_db()
        self.assertEqual(self.minutes.version, 1)
        self.assertNotIn("MEINE NICHT GESPEICHERTEN EINGABEN", self.minutes.markdown)

    def _assert_rejected_action(self, action, version, fields, reason=""):
        self.minutes.refresh_from_db()
        current = self.minutes
        before = (current.version, current.state, current.markdown, current.public_markdown,
                  current.kind, current.published_version, current.public_snapshot,
                  current.versions.count())
        url = f"/sitzungen/{self.meeting.pk}/niederschrift/"
        response = self.client.post(url, {"action": action, "version": version,
                                         "reason": reason, **fields})
        self.assertContains(response, "Änderung nicht übernommen.")
        self.assertContains(response, f'name="version" value="{before[0]}"')
        self.assertContains(response, 'name="markdown" rows="19" maxlength="200000"')
        self.assertContains(response, 'GESPEICHERT INTERN')
        self.assertContains(response, 'GESPEICHERT OEFFENTLICH')
        self.assertEqual(response.context["shown"]["markdown"], before[2])
        self.assertEqual(response.context["shown"]["public_markdown"], before[3])
        self.assertIn("GESPEICHERT INTERN", str(response.context["preview"]))
        self.assertNotIn("ABGELEHNT", str(response.context["preview"]))
        self.minutes.refresh_from_db()
        self.assertEqual((current.version, current.state, current.markdown, current.public_markdown,
                          current.kind, current.published_version, current.public_snapshot,
                          current.versions.count()), before)
        return response

    def _save_marker_text(self):
        self.action("save", data={"kind": "course", "markdown": "GESPEICHERT INTERN",
                                 "public_markdown": "GESPEICHERT OEFFENTLICH"})

    def test_rejected_stale_chair_review_shows_actual_current_review_text(self):
        self._save_marker_text()
        self.action("scribe_check")
        self.minutes.refresh_from_db()
        self.client.force_login(self.chair)
        session = self.client.session
        session["context_id"] = str(self.h.pk)
        session.save()
        response = self._assert_rejected_action("chair_check", self.minutes.version - 1,
                                               {"markdown": "ABGELEHNT INTERN",
                                                "public_markdown": "ABGELEHNT OEFFENTLICH",
                                                "kind": "result"})
        self.assertContains(response, 'value="chair_check"')
        self.assertNotContains(response, "ABGELEHNT")

    def test_rejected_publication_or_correction_never_displays_unstored_text(self):
        self._save_marker_text()
        self.approve()
        self.minutes.refresh_from_db()
        response = self._assert_rejected_action("publish", self.minutes.version - 1,
                                               {"markdown": "ABGELEHNT INTERN",
                                                "public_markdown": "ABGELEHNT OEFFENTLICH"},
                                               reason="Prüfvermerk")
        self.assertContains(response, 'value="publish"')
        self.assertNotContains(response, "ABGELEHNT")
        self._assert_rejected_action("correct", self.minutes.version, {})

    def test_rejected_edit_keeps_recovery_copy_outside_current_form(self):
        self._save_marker_text()
        self.minutes.refresh_from_db()
        for action, version in (("save", self.minutes.version - 1),
                                ("scribe_check", self.minutes.version)):
            with self.subTest(action=action):
                response = self._assert_rejected_action(action, version,
                                                         {"markdown": "ABGELEHNT ENTWURF"})
                self.assertContains(response, "Nicht gespeicherte Eingaben.")
                self.assertContains(response, 'id="minutes-rejected-private"')
                self.assertNotContains(response, 'id="minutes-rejected-public"')
                self.assertNotContains(response, 'name="minutes-rejected-private"')
                self.assertContains(response, "ABGELEHNT ENTWURF", count=1)
                self.assertContains(response,
                    'name="markdown" rows="19" maxlength="200000" >GESPEICHERT INTERN</textarea>')
        self.action("scribe_check")
        self.minutes.refresh_from_db()
        response = self._assert_rejected_action("save", self.minutes.version - 1,
                                               {"markdown": "ABGELEHNT ENTWURF"})
        self.assertContains(response, 'id="minutes-rejected-private"')
        self.assertContains(response, "ABGELEHNT ENTWURF", count=1)
        self.assertNotContains(response, 'value="save"')

    def test_correction_reason_archived(self):
        self.approve();self.action('correct',reason='Berichtigung beraten');self.assertEqual(self.minutes.versions.latest('version').reason,'Berichtigung beraten')

    def test_journal_minutes_replay(self):
        from .session_transfer import bundle,apply
        self.meeting.refresh_from_db();data=bundle(self.meeting);apply(data,self.meeting);apply(data,self.meeting)
        self.assertEqual(self.minutes.versions.count(),1)


class MinutesEmptyArchiveTests(MeetingFixture, TestCase):
    def test_numeric_version_link_before_first_draft_explains_unavailable_archive(self):
        url = f"/sitzungen/{self.meeting.pk}/niederschrift/"
        response = self.client.get(url, {"version": "2"})
        self.assertContains(response, "Noch keine Niederschrift angelegt")
        self.assertContains(response, "Archivfassung nicht verfügbar")
        self.assertNotContains(response, 'value="create"')
        self.assertNotContains(response, "Archivfassung 2")
