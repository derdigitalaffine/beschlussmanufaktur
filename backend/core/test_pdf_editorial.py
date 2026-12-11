"""Visual PDF export contract tests: layout, content and tenant separation."""
import io
from unittest.mock import patch
from django.test import SimpleTestCase
from pypdf import PdfReader
from .document_export import export


class PdfEditorialDesignTests(SimpleTestCase):
    @patch('core.models.PortalConfiguration.objects.filter')
    def test_pdf_has_brand_heading_content_tables_and_footer(self, filter_mock):
        filter_mock.return_value.first.return_value = type('Brand', (), {
            'title': 'Musterkommune', 'color': '#245846',
        })()
        data, mime = export(
            'Beratungsunterlage', '# Ausgangslage\n\nEin ausführlicher Sachverhalt.\n\n'
            '| Punkt | Ergebnis |\n| --- | --- |\n| Prüfung | Erledigt |\n\n'
            '## Beschlussvorschlag\n\nDie Verwaltung wird beauftragt.',
            subtitle='Vorlage 2026/12', organization_id=7,
            metadata=['Anlage 1 · Seiten 3–4'],
        )
        self.assertEqual(mime, 'application/pdf')
        pdf = PdfReader(io.BytesIO(data))
        text = '\n'.join(page.extract_text() for page in pdf.pages)
        for term in ('Musterkommune', 'Beratungsunterlage', 'Vorlage 2026/12',
                     'Ausgangslage', 'Prüfung', 'Erledigt',
                     'Beschlussvorschlag', 'Anlage 1', 'Seite 1'):
            self.assertIn(term, text)
        self.assertEqual(pdf.metadata.title, 'Beratungsunterlage')
        self.assertEqual(pdf.root_object["/Lang"], "de-DE")
        self.assertIs(pdf.root_object["/ViewerPreferences"]["/DisplayDocTitle"].value, True)

    def test_standalone_bookmarks_follow_visible_headings_and_pages(self):
        markdown = (
            "# Rückblick &amp; Eröffnung\n\nProsa ohne Lesezeichen.\n\n"
            "### Prüfschritte\n\n"
            + "Die Arbeitsgruppe hat beraten und den Sachverhalt dokumentiert.\n\n" * 70
            + "#### Unterpunkt\n\nSo geht es weiter.\n\n"
            "## Prüfschritte\n\nZweiter Abschnitt zum gleichen Thema.\n\n"
            "# Ausblick\n\nLetzter Abschnitt."
        )
        data, _ = export("Musterunterlage", markdown, metadata=["Anlage 1"])
        pdf = PdfReader(io.BytesIO(data))
        root, children, end = pdf.outline
        first, nested, repeated = children
        self.assertEqual(root.title, "Rückblick & Eröffnung")
        self.assertEqual(first.title, repeated.title)
        self.assertEqual(first.title, "Prüfschritte")
        self.assertEqual(end.title, "Ausblick")

        (subsection,) = nested
        self.assertEqual(subsection.title, "Unterpunkt")
        target_pages = [pdf.get_destination_page_number(item) for item in (root, first, subsection, repeated, end)]
        self.assertEqual(target_pages, sorted(target_pages))
        self.assertGreater(target_pages[2], target_pages[1])
        self.assertEqual(subsection.typ, "/XYZ")
        self.assertIsNotNone(subsection.top)
        page = pdf.pages[target_pages[2]].extract_text()
        self.assertIn("Unterpunkt", page)
        self.assertNotIn("/StructTreeRoot", pdf.root_object)
        self.assertTrue(all("/Annots" not in p for p in pdf.pages))  # No external or hidden inline links.

    def test_standalone_outline_ignores_suppressed_title_and_plain_paragraphs(self):
        data, _ = export("Titel", "# Titel\n\n#### Sichtbarer Abschnitt\n\nInhalt.",
                         suppress_body_title=True)
        pdf = PdfReader(io.BytesIO(data))
        self.assertEqual([item.title for item in pdf.outline], ["Sichtbarer Abschnitt"])
        plain, _ = export("Nur Text", "Ein Absatz.\n\n- Erster Punkt")
        self.assertEqual(PdfReader(io.BytesIO(plain)).outline, [])

    def test_long_body_paginated_without_loss(self):
        body = '# Sachstand\n\n' + ('Ein Satz mit belastbarem Inhalt.\n\n' * 140)
        data, _ = export('Umfangreiche Vorlage', body)
        pdf = PdfReader(io.BytesIO(data))
        self.assertGreater(len(pdf.pages), 1)
        self.assertIn('Seite 2', pdf.pages[1].extract_text())
        self.assertIn('Ein Satz mit belastbarem Inhalt.', pdf.pages[-1].extract_text())

    def test_table_continues_long_cell_with_header_and_without_text_loss(self):
        items = [f"Eintrag{i:03d} erläutert den Beschluss ausführlich." for i in range(160)]
        markdown = (
            "| Abschnitt | Erläuterung |\n| --- | --- |\n"
            "| Maßnahme A | " + " ".join(items) + " |\n"
            "| Maßnahme B | Abschließender Hinweis. |\n"
        )
        data, _ = export("Vorlage zur Beratung", markdown)
        pdf = PdfReader(io.BytesIO(data))
        pages = [page.extract_text() for page in pdf.pages]
        self.assertGreater(len(pages), 2)
        for text in pages:
            self.assertIn("Abschnitt", text)
            self.assertIn("Erläuterung", text)
        joined = "\n".join(pages)
        self.assertEqual(joined.count("Maßnahme A"), 1)
        for i in range(160):
            self.assertEqual(joined.count(f"Eintrag{i:03d}"), 1)
        self.assertIn("Abschließender Hinweis.", pages[-1])

    def test_invalid_export_format_rejected(self):
        with self.assertRaises(ValueError):
            export('Test', 'Inhalt', 'html')
