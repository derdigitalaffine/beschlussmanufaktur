import hashlib
import io
from tempfile import TemporaryDirectory

from django.test import TestCase, override_settings
from django.core.files.base import ContentFile
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from pypdf import PdfReader

from .invitation_packets import packet
from .minutes_service import create, renderable_minutes
from .meetings_service import meeting_snapshot
from .document_export import blocks
from .models import AgendaItem, Attachment, MeetingGuest, MeetingParticipant, Template, TemplateKind, TemplateVersion
from .templates_service import archive
from .test_meetings import MeetingFixture


class AgendaReadingFixture(MeetingFixture):
    def setUp(self):
        super().setUp()
        kind = TemplateKind.objects.create(organization=self.org, name="Beschlussvorlage")
        self.template = Template.objects.create(
            organization=self.org, kind=kind, author=self.clerk, subject="Schulweg gestalten",
            markdown="Neue Querung am Rathaus", state="ready", number="2026/007",
        )
        archive(self.template, self.clerk, "Musterfassung")
        self.item_public = self.item()
        self.item_public.template = self.template
        self.item_public.markdown = "**Sachverhalt der öffentlichen Beratung**"
        self.item_public.save()
        self.item_private = self.item(False)
        self.item_private.position = 2
        self.item_private.save()

    def url(self, item):
        return reverse("meeting_agenda_read", args=[self.meeting.pk, item.pk])


class AgendaReadingTests(AgendaReadingFixture, TestCase):
    def test_titles_open_read_only_item_and_actual_version_pdf(self):
        detail = self.client.get(reverse("meeting_detail", args=[self.meeting.pk]))
        self.assertContains(detail, f'href="{self.url(self.item_public)}"')
        self.assertContains(detail, f'href="{self.url(self.item_public)}#vorlage"')
        top = self.client.get(self.url(self.item_public))
        self.assertContains(top, "Sachverhalt der öffentlichen Beratung")
        self.assertContains(top, "Neue Querung am Rathaus")
        self.assertNotContains(top, self.item_private.title)
        self.assertContains(top, 'aria-label="Unterlagen zu diesem TOP"')
        self.assertContains(top, 'href="#top-text"', count=1)
        self.assertContains(top, 'href="#vorlage"', count=1)
        self.assertNotContains(top, 'href="#anlagen"')
        html = top.content.decode()
        self.assertLess(html.index('href="#top-text"'), html.index('href="#vorlage"'))
        self.assertLess(html.index('id="top-text"'), html.index('id="vorlage"'))
        pdf_url = reverse("template_version_export", args=[self.template.pk, "pdf", 1])
        self.assertContains(top, f'href="{pdf_url}"')
        self.assertTrue(self.client.get(pdf_url).content.startswith(b"%PDF"))
        self.assertEqual(self.client.post(self.url(self.item_public)).status_code, 405)

    def test_meeting_reader_shows_facts_and_distinct_document_actions(self):
        detail = self.client.get(reverse("meeting_detail", args=[self.meeting.pk]))
        self.assertContains(detail, 'aria-label="Sitzungsdaten"')
        for label in ("Termin", "Ort", "Gremium"):
            self.assertContains(detail, f"</span>\n{label}</dt>")
        public = self.url(self.item_public)
        private = self.url(self.item_private)
        self.assertContains(detail, f'href="{public}"', count=1)
        self.assertContains(detail, f'href="{public}#vorlage"', count=1)
        self.assertContains(detail, f'aria-describedby="agenda-paper-{self.item_public.pk}"')
        self.assertContains(detail, "Vorlage öffnen", count=1)
        self.assertContains(detail, f'href="{private}"', count=1)
        self.assertNotContains(detail, f'href="{private}#vorlage"')
        self.assertContains(detail, "TOP 1 ÖS")
        self.assertContains(detail, "TOP 1 NÖS")
        html = detail.content.decode()
        self.assertLess(html.index('id="tagesordnung"'), html.index('id="ablauf"'))
        self.assertNotContains(self.client.get(public), 'href="#anlagen"')

    def test_template_link_names_distinguish_public_and_private_top_one(self):
        self.item_private.title = self.item_public.title
        self.item_private.template = self.template
        self.item_private.save(update_fields=["title", "template"])
        detail = self.client.get(reverse("meeting_detail", args=[self.meeting.pk]))
        for item, label in ((self.item_public, "TOP 1 ÖS"), (self.item_private, "TOP 1 NÖS")):
            with self.subTest(label=label):
                href = f'{self.url(item)}#vorlage'
                description_id = f'agenda-paper-{item.pk}'
                self.assertContains(detail, f'href="{href}"', count=1)
                html = detail.content.decode()
                action = html.split(f'href="{href}"', 1)[1].split("</a>", 1)[0]
                self.assertIn(f'aria-describedby="{description_id}"', action)
                self.assertIn(f'Vorlage öffnen<span class="visually-hidden"> zu {label}</span>', action)

    def test_detail_loads_a_repeated_template_version_once_and_keeps_each_top_target(self):
        items = [self.item_public]
        for position in range(3, 10):
            items.append(AgendaItem.objects.create(
                meeting=self.meeting, proposed_by=self.clerk, position=position, public=True,
                title=f"Beispiel-TOP {position}", template=self.template,
            ))
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(reverse("meeting_detail", args=[self.meeting.pk]))
        table = connection.ops.quote_name(TemplateVersion._meta.db_table)
        reads = [query for query in queries if f"FROM {table}" in query["sql"]]
        self.assertEqual(len(reads), 1)
        self.assertContains(response, "Vorlage öffnen", count=len(items))
        for item in items:
            self.assertContains(response, f'href="{self.url(item)}#vorlage"', count=1)
        papers = [item['template'] for item in meeting_snapshot(self.meeting, self.c)['items'] if item['template']]
        papers[0]['attachments'].append({'name': 'Nur diese Arbeitskopie'})
        self.assertEqual(papers[1]['attachments'], [])

    def test_reader_returns_to_exact_agenda_link_across_groups_and_reordering(self):
        meeting_url = reverse("meeting_detail", args=[self.meeting.pk])

        def check_targets():
            detail = self.client.get(meeting_url)
            for item in (self.item_public, self.item_private):
                anchor = f"agenda-top-{item.pk}"
                self.assertContains(detail, f'id="{anchor}" href="{self.url(item)}"', count=1)
                self.assertContains(self.client.get(self.url(item)), f'href="{meeting_url}#{anchor}"', count=1)

        check_targets()
        preceding = self.item()
        preceding.position = 10
        preceding.save(update_fields=["position"])
        self.item_public.position = 11
        self.item_public.save(update_fields=["position"])
        check_targets()

    def test_read_and_edit_routes_are_distinct_and_edit_can_save(self):
        item = self.item_public
        read = self.url(item)
        edit = reverse("meeting_agenda_edit", args=[self.meeting.pk, item.pk])
        self.assertNotEqual(read, edit)
        self.assertContains(self.client.get(read), f'href="{edit}"')
        self.assertContains(self.client.get(edit), 'name="expected_version"')
        self.meeting.refresh_from_db()
        response = self.client.post(edit, {
            "expected_version": self.meeting.version, "position": 1,
            "title": "Geänderter öffentlicher TOP", "template": str(self.template.pk),
            "markdown": item.markdown, "public": "on",
        })
        self.assertRedirects(response, reverse("meeting_detail", args=[self.meeting.pk]) + f"#agenda-top-{item.pk}")
        self.assertContains(self.client.get(read), "Geänderter öffentlicher TOP")

    def test_approved_attached_file_can_be_downloaded_from_the_top(self):
        with TemporaryDirectory() as root, override_settings(MEDIA_ROOT=root):
            content = b"Fiktive Anlage zum Schulweg"
            asset = Attachment(template=self.template, name="Lageplan.txt", size=len(content),
                               media_type="text/plain", checked=True, digest=hashlib.sha256(content).hexdigest())
            asset.file.save("fixture.txt", ContentFile(content))
            self.template.version = 2
            self.template.save(update_fields=["version"])
            archive(self.template, self.clerk, "Musteranlage beigefügt")
            href = reverse("attachment_download", args=[asset.pk])
            top = self.client.get(self.url(self.item_public))
            self.assertContains(top, f'href="{href}"')
            self.assertContains(top, 'href="#anlagen"', count=1)
            self.assertContains(top, 'id="anlagen"', count=1)
            self.assertContains(top, 'aria-labelledby="top-attachments" tabindex="-1"')
            self.assertContains(top, '<h2 id="top-attachments">Anlagen zur Vorlage</h2>', html=True)
            html = top.content.decode()
            self.assertLess(html.index('href="#anlagen"'), html.index("Neue Querung am Rathaus"))
            self.assertLess(html.index('id="vorlage"'), html.index('id="anlagen"'))
            self.assertEqual(b"".join(self.client.get(href).streaming_content), content)
            asset.checked = False
            asset.save(update_fields=["checked"])
            reread = self.client.get(self.url(self.item_public))
            self.assertNotContains(reread, f'href="{href}"')
            self.assertContains(reread, "Lageplan.txt")

    def test_public_part_of_session_does_not_grant_private_item_or_template_access(self):
        MeetingGuest.objects.create(meeting=self.meeting, membership=self.m,
                                    expires_at=self.meeting.ends_at, private=False)
        self.client.force_login(self.member)
        session=self.client.session;session["context_id"]=str(self.m.pk);session.save()
        response = self.client.get(self.url(self.item_public))
        self.assertContains(response, "Sachverhalt der öffentlichen Beratung")
        self.assertNotContains(response, "Neue Querung am Rathaus")
        self.assertNotContains(response, 'href="#vorlage"')
        self.assertNotContains(response, 'href="#anlagen"')
        self.assertEqual(self.client.get(self.url(self.item_private)).status_code, 404)
        live = self.client.get(reverse("live_workspace", args=[self.meeting.pk]))
        self.assertContains(live, f'href="{self.url(self.item_public)}"')
        self.assertNotContains(live, str(self.item_private.pk))
        self.assertNotContains(live, "Teilnehmende der Sitzung")

    def test_internal_pdf_jumps_to_corresponding_item_and_template(self):
        self.item_public.markdown += "\n\n" + "\n\n".join(f"Fiktive Zeile {i}" for i in range(75))
        self.item_public.save(update_fields=["markdown"])
        issue = self.invite()
        reader = PdfReader(io.BytesIO(packet(issue.snapshot, self.c)))
        by_id = {page.indirect_reference.idnum: page for page in reader.pages}
        annotations = [ref.get_object() for page in reader.pages for ref in page.get("/Annots", ())]
        self.assertEqual(len(annotations), 3)  # two TOPs and one linked template
        for link in annotations:
            self.assertEqual(link["/Subtype"], "/Link")
            self.assertNotIn("/A", link)
            target = link["/Dest"]
            self.assertIn(target[0].indirect_reference.idnum, by_id)
        appendix = by_id[annotations[1]["/Dest"][0].indirect_reference.idnum]
        self.assertIn("Schulweg gestalten", appendix.extract_text())
        self.assertIn("Neue Querung am Rathaus", appendix.extract_text())
        self.assertNotEqual(annotations[1]["/Dest"][0].indirect_reference.idnum,
                            reader.pages[0].indirect_reference.idnum)

    def test_roster_is_a_table_in_live_and_minutes_export_without_changing_archive_source(self):
        participant = MeetingParticipant.objects.create(meeting=self.meeting, user=self.member,
            name="Alex | Muster", function="Vorsitz & Team", present=True, voting=True)
        self.invite()
        live = self.client.get(reverse("live_workspace", args=[self.meeting.pk]))
        self.assertContains(live, '<caption>Teilnehmende der Sitzung</caption>', html=True)
        self.assertContains(live, "<strong>Alex | Muster</strong>", html=True)
        detail = self.client.get(reverse("meeting_detail", args=[self.meeting.pk]))
        self.assertContains(detail, '<caption>Teilnehmende der Sitzung</caption>', html=True)
        self.meeting.refresh_from_db()
        self.meeting.state = "finished"
        self.meeting.save(update_fields=["state"])
        minutes = create(self.c, self.meeting.pk, self.meeting.version)
        parsed = [block for tag, block in blocks(minutes.markdown) if tag == "table"]
        self.assertEqual(parsed[0][1], [participant.name, participant.function, "Anwesend", "Stimmberechtigt"])
        url = reverse("minutes", args=[self.meeting.pk])
        self.assertContains(self.client.get(url), "<th>Anwesenheit / Stimmrecht</th>", html=True)
        response = self.client.get(reverse("minutes_export", args=[self.meeting.pk, 1, "pdf"]))
        reader = PdfReader(io.BytesIO(response.content))
        pdf_text = "\n".join(page.extract_text() for page in reader.pages)
        self.assertIn("Erfasste Anwesenheit", pdf_text)
        self.assertIn("Alex | Muster", pdf_text)
        legacy = "# Protokoll\n\n## Besetzung\n\n- Alex | Muster · Rat\n\n## Anwesenheitsverlauf und Ausschlüsse\n"
        self.assertIn(("table", [["Name", "Funktion"], ["Alex | Muster", "Rat"]]), blocks(renderable_minutes(legacy)))
        self.assertEqual(minutes.versions.get(version=1).snapshot["markdown"], minutes.markdown)

    def test_long_participant_table_repeats_headers_across_pdf_pages(self):
        MeetingParticipant.objects.bulk_create([
            MeetingParticipant(meeting=self.meeting, name=f"Musterperson {index:02d}", function="Ratsmitglied",
                               present=True, voting=True) for index in range(55)
        ])
        self.invite()
        self.meeting.refresh_from_db()
        self.meeting.state = "finished"
        self.meeting.save(update_fields=["state"])
        create(self.c, self.meeting.pk, self.meeting.version)
        response = self.client.get(reverse("minutes_export", args=[self.meeting.pk, 1, "pdf"]))
        reader = PdfReader(io.BytesIO(response.content))
        roster_pages = [text for p in reader.pages if "Musterperson" in (text := p.extract_text())]
        self.assertGreaterEqual(len(roster_pages), 2)
        self.assertTrue(all("Erfasste Anwesenheit" in text for text in roster_pages))
        self.assertIn("Musterperson 54", roster_pages[-1])

    def test_packet_only_keeps_its_own_internal_links_not_attachment_actions(self):
        from reportlab.pdfgen.canvas import Canvas
        from .meetings_service import meeting_snapshot

        output = io.BytesIO()
        source = Canvas(output)
        source.drawString(40, 750, "Fiktiver Originalanhang")
        source.linkURL("https://example.invalid/", (40, 730, 150, 750), relative=0)
        source.save()
        asset = output.getvalue()
        snapshot = meeting_snapshot(self.meeting)
        snapshot["items"][0]["template"]["attachments"] = [{
            "id": "test-attachment", "name": "Fiktiver Originalanhang.pdf", "media_type": "application/pdf",
            "checked": True, "digest": hashlib.sha256(asset).hexdigest(),
        }]
        reader = PdfReader(io.BytesIO(packet(snapshot, asset_loader=lambda _: asset)))
        self.assertIn("Fiktiver Originalanhang", reader.pages[-1].extract_text())
        self.assertFalse(reader.pages[-1].get("/Annots"))
        self.assertTrue(reader.pages[0].get("/Annots"))
        self.assertTrue(all("/Dest" in link.get_object() for link in reader.pages[0]["/Annots"]))

class AgendaPlanningTests(MeetingFixture, TestCase):
    def test_create_returns_to_new_top_and_ignores_forged_removal(self):
        item = self.item()
        self.meeting.refresh_from_db()
        url = reverse('meeting_agenda_new', args=[self.meeting.pk])
        page = self.client.get(url)
        self.assertNotContains(page, 'Stammdaten speichern')
        self.assertNotContains(page, 'name="removed"')
        self.assertEqual(page.context['form']['position'].value(), item.position + 1)
        result = self.client.post(url, {
            'title': 'Beratung', 'position': 2, 'public': 'on',
            'expected_version': self.meeting.version, 'removed': 'on',
        })
        saved = self.meeting.items.get(title='Beratung')
        self.assertFalse(saved.removed)
        self.assertRedirects(result, reverse('meeting_detail', args=[self.meeting.pk]) + f'#agenda-top-{saved.pk}')

    def test_invitation_switches_to_amendment_and_member_has_no_edit_action(self):
        item = self.item()
        self.invite()
        detail = reverse('meeting_detail', args=[self.meeting.pk])
        edit = reverse('meeting_agenda_edit', args=[self.meeting.pk, item.pk])
        change = reverse('meeting_amendment', args=[self.meeting.pk])
        page = self.client.get(detail)
        self.assertContains(page, change)
        self.assertNotContains(page, f'href="{edit}"')
        self.assertRedirects(self.client.get(edit), detail + '#tagesordnung')
        self.client.force_login(self.member)
        session = self.client.session
        session['context_id'] = str(self.m.pk)
        session.save()
        page = self.client.get(detail)
        self.assertNotContains(page, change)
        self.assertNotContains(page, 'Kontrollierte Rückgabe')
        self.assertEqual(self.client.post(edit, {'title': 'Unzulässig'}).status_code, 403)
