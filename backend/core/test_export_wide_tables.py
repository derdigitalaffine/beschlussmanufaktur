import io
import re

from django.test import TestCase
from django.urls import reverse
from docx import Document
from pypdf import PdfReader

from .document_export import blocks, export
from .models import Membership, Organization, Template, User


def table_source(columns, row_count, long_cell=None):
    rows = [[f"K{col:02d}" for col in range(1, columns + 1)]]
    for row in range(1, row_count + 1):
        values = [f"R{row:02d}S{col:02d}" for col in range(1, columns + 1)]
        if long_cell and row == 2:
            values[6] += "<br>" + long_cell
        rows.append(values)
    lines = ["| " + " | ".join(rows[0]) + " |",
             "| " + " | ".join("---" for _ in rows[0]) + " |"]
    lines += ["| " + " | ".join(row) + " |" for row in rows[1:]]
    return "Einleitung vor der Tabelle.\n\n" + "\n".join(lines) + "\n\nSchluss nach der Tabelle.", rows


def pdf_content(binary):
    reader = PdfReader(io.BytesIO(binary))
    pages = []
    positions = {}
    for page_index, page in enumerate(reader.pages):
        def visitor(text, cm, tm, _font, _size):
            x = cm[4] + tm[4] * cm[0] + tm[5] * cm[2]
            y = cm[5] + tm[4] * cm[1] + tm[5] * cm[3]
            value = text.strip()
            if value:
                positions.setdefault(value, []).append((page_index, x, y))
        pages.append(page.extract_text(visitor_text=visitor))
    return pages, positions


class WideTablePDFTests(TestCase):
    def setUp(self):
        org = Organization.objects.create(name="Fiktive Gemeinde", kind="municipality")
        user = User.objects.create_user(username="table-author", email="table-author@example.invalid")
        member = Membership.objects.create(organization=org, user=user, role="author")
        self.client.force_login(user)
        session = self.client.session
        session["context_id"] = str(member.pk)
        session.save()

    def assert_cells_once(self, extracted, columns, rows):
        for row in range(1, rows + 1):
            for col in range(1, columns + 1):
                marker = f"R{row:02d}S{col:02d}"
                self.assertEqual(extracted.count(marker), 1, marker)

    def test_authorized_archive_wide_pdf_keeps_rows_and_docx_original_table(self):
        source, rows = table_source(9, 32)
        result = self.client.post(reverse("template_new"), {
            "subject": "Fiktive breite Tabelle", "classification": "internal", "markdown": source,
            "expected_version": 1, "reason": "Fiktiver Entwurf", "kind": "default:Beschlussvorlage",
        })
        self.assertEqual(result.status_code, 302)
        item = Template.objects.get(subject="Fiktive breite Tabelle")
        self.assertEqual(item.versions.get(version=1).snapshot["markdown"].strip(), source.strip())
        result = self.client.get(reverse("template_version_export", args=[item.pk, "pdf", 1]))
        self.assertEqual(result.status_code, 200)
        pages, positions = pdf_content(result.content)
        extracted = "\n".join(pages)
        self.assert_cells_once(extracted, 9, 32)
        self.assertIn("Tabellenteil 1 von 2 · Spalten 1–5", extracted)
        self.assertIn("Tabellenteil 2 von 2 · Spalten 6–9", extracted)
        self.assertIn("Teil 1/2", extracted)
        self.assertIn("Teil 2/2", extracted)
        self.assertGreaterEqual(sum("K01" in page for page in pages), 2)
        self.assertGreaterEqual(sum("K06" in page for page in pages), 2)
        self.assertLess(extracted.index("Einleitung vor der Tabelle."), extracted.index("R01S01"))
        self.assertLess(extracted.index("R32S09"), extracted.index("Schluss nach der Tabelle."))
        # Interior short rows are aligned horizontally, the generated ordinal
        # sits in a separate preceding cell for the same source row in each panel.
        for row_number in (2, 15, 30):
            for start, end in ((1, 5), (6, 9)):
                markers = [f"R{row_number:02d}S{col:02d}" for col in range(start, end + 1)]
                cell_positions = [positions[marker][0] for marker in markers]
                page, x, y = cell_positions[0]
                self.assertTrue(all(p == page and abs(cy - y) < 0.6
                                    for p, cx, cy in cell_positions))
                self.assertEqual(sorted(cx for _, cx, _ in cell_positions),
                                 [cx for _, cx, _ in cell_positions])
                self.assertEqual(len(set(round(cx) for _, cx, _ in cell_positions)), len(markers))
                self.assertTrue(any(p == page and nx < x and abs(ny - y) < 0.6
                                    for p, nx, ny in positions.get(str(row_number), [])),
                                f"Row {row_number}, columns {start}–{end}")

        result = self.client.get(reverse("template_version_export", args=[item.pk, "docx", 1]))
        self.assertEqual(result.status_code, 200)
        doc = Document(io.BytesIO(result.content))
        self.assertEqual(len(doc.tables), 1)
        self.assertEqual(len(doc.tables[0].columns), 9)
        self.assertEqual([[cell.text for cell in row.cells] for row in doc.tables[0].rows], rows)
        item.refresh_from_db()
        self.assertEqual(item.version, 1)
        self.assertEqual(item.markdown.strip(), source.strip())
        self.assertEqual(item.versions.count(), 1)

    def test_wide_table_in_packet_preserves_oversized_cell_and_repeated_headers(self):
        tokens = [f"L{i:04d}Z" for i in range(1, 241)]
        cell = "Änderung & Prüfung<br>" + " ".join(tokens) + "<br>Schlussmarke"
        source, _ = table_source(17, 4, cell)
        parts = [("internal_heading", ("bm-top-1", "Fiktiver TOP")), *blocks(source)]
        binary, mime = export("Fiktives Paket", "", "pdf", pdf_parts=parts, number_pages=False)
        self.assertEqual(mime, "application/pdf")
        pages, _ = pdf_content(binary)
        extracted = "\n".join(pages)
        self.assert_cells_once(extracted, 17, 4)
        for part, column_range in enumerate(("1–5", "6–10", "11–15", "16–17"), 1):
            self.assertIn(f"Tabellenteil {part} von 4 · Spalten {column_range}", extracted)
        self.assertIn("Änderung &", extracted)
        self.assertIn("Prüfung", extracted)
        self.assertEqual(re.findall(r"L\d{4}Z", extracted), tokens)
        self.assertEqual(extracted.count("Schlussmarke"), 1)
        long_cell_pages = [page for page in pages if re.search(r"L\d{4}Z", page)]
        self.assertGreater(len(long_cell_pages), 1)
        self.assertTrue(all("K06" in page and "K10" in page and "Teil 2/4" in page
                            for page in long_cell_pages))
        self.assertIn("Fiktiver TOP", extracted)
        self.assertIn("Schluss nach der Tabelle.", extracted)

    def test_eight_columns_keep_original_table_without_generated_row_labels(self):
        source, _ = table_source(8, 3)
        binary, _ = export("Fiktiv", source, "pdf")
        pages, positions = pdf_content(binary)
        extracted = "\n".join(pages)
        self.assert_cells_once(extracted, 8, 3)
        self.assertNotIn("Tabellenteil", extracted)
        self.assertNotIn("Zeile", extracted)
        coords = [positions[f"R02S{column:02d}"][0] for column in range(1, 9)]
        self.assertEqual(len(set(round(x) for _, x, _ in coords)), 8)
        self.assertTrue(all(p == coords[0][0] and abs(y - coords[0][2]) < 0.6
                            for p, x, y in coords))
