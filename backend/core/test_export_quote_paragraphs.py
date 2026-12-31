import io

from django.test import TestCase
from django.urls import reverse
from docx import Document
from pypdf import PdfReader

from .document_export import blocks, export, MAX_QUOTE_DEPTH, QUOTE_INDENT_PT
from .models import Membership, Organization, Template, User

SOURCE = """Normaler Beginn.

> Erstes Zitat.
>
> Zweiter Absatz.
>
> > Inneres Zitat.
>
> Äußeres Ende.

Normaler Schluss.

> Getrenntes Zitat mit **Fett** & Text.

Normaler Abschluss.
"""
EXPECTED = [
    ("p", "Normaler Beginn."),
    ("quote:1", "Erstes Zitat."),
    ("quote:1", "Zweiter Absatz."),
    ("quote:2", "Inneres Zitat."),
    ("quote:1", "Äußeres Ende."),
    ("p", "Normaler Schluss."),
    ("quote:1", "Getrenntes Zitat mit Fett & Text."),
    ("p", "Normaler Abschluss."),
]


def text_positions(pdf, markers):
    positions = {}
    reader = PdfReader(io.BytesIO(pdf))
    def visit(text, cm, tm, font, size):
        # Paragraphs in ReportLab use translated canvas and text matrices.
        x = cm[4] + tm[4] * cm[0] + tm[5] * cm[2]
        for marker in markers:
            if marker in text:
                positions.setdefault(marker, []).append(x)
    for page in reader.pages:
        page.extract_text(visitor_text=visit)
    return positions


class QuoteRenderingAssertions:
    def assert_pdf_quotes(self, binary):
        phrases = [text for _, text in EXPECTED]
        reader = PdfReader(io.BytesIO(binary))
        extracted = "\n".join(page.extract_text() for page in reader.pages)
        self.assertEqual([extracted.count(phrase) for phrase in phrases], [1] * len(phrases))
        self.assertEqual(sorted(phrases, key=extracted.index), phrases)
        positions = text_positions(binary, phrases)
        for phrase in phrases:
            self.assertEqual(len(positions[phrase]), 1, phrase)
        body_x = positions[phrases[0]][0]
        for tag, phrase in EXPECTED:
            depth = int(tag.split(":")[1]) if tag.startswith("quote:") else 0
            self.assertAlmostEqual(positions[phrase][0], body_x + QUOTE_INDENT_PT * depth, delta=0.5)

    def assert_docx_quotes(self, binary):
        doc = Document(io.BytesIO(binary))
        phrases = [text for _, text in EXPECTED]
        paragraphs = [paragraph for paragraph in doc.paragraphs if paragraph.text in phrases]
        self.assertEqual([p.text for p in paragraphs], phrases)
        for paragraph, (tag, _) in zip(paragraphs, EXPECTED):
            if tag.startswith("quote:"):
                self.assertEqual(paragraph.style.name, "Quote")
                self.assertEqual(paragraph.paragraph_format.left_indent.pt,
                                 QUOTE_INDENT_PT * int(tag.split(":")[1]))
            else:
                self.assertEqual(paragraph.style.name, "Normal")
                self.assertIsNone(paragraph.paragraph_format.left_indent)


class ExportQuoteParagraphTests(QuoteRenderingAssertions, TestCase):
    def setUp(self):
        org = Organization.objects.create(name="Fiktive Gemeinde", kind="municipality")
        user = User.objects.create_user(username="quote-author", email="quote-author@example.invalid")
        context = Membership.objects.create(organization=org, user=user, role="author")
        self.client.force_login(user)
        session = self.client.session
        session["context_id"] = str(context.pk)
        session.save()

    def test_archived_template_pdf_and_docx_keep_quote_boundaries(self):
        self.assertEqual(blocks(SOURCE), EXPECTED)
        response = self.client.post(reverse("template_new"), {
            "subject": "Test Zitate", "classification": "internal", "markdown": SOURCE,
            "expected_version": 1, "reason": "Fiktiver Entwurf", "kind": "default:Beschlussvorlage",
        })
        self.assertEqual(response.status_code, 302)
        obj = Template.objects.get(subject="Test Zitate")
        self.assertEqual(obj.versions.count(), 1)
        self.assertEqual(obj.versions.get(version=1).snapshot["markdown"].strip(), SOURCE.strip())
        for fmt in ("pdf", "docx"):
            with self.subTest(format=fmt):
                exported = self.client.get(reverse("template_version_export", args=[obj.pk, fmt, 1]))
                self.assertEqual(exported.status_code, 200)
                if fmt == "pdf":
                    self.assert_pdf_quotes(exported.content)
                else:
                    self.assert_docx_quotes(exported.content)
        obj.refresh_from_db()
        self.assertEqual(obj.version, 1)
        self.assertEqual(obj.markdown.strip(), SOURCE.strip())

    def test_packet_parts_use_same_quote_rendering(self):
        # The packet builder extends its own list with blocks(markdown) and
        # passes that unchanged list to the PDF renderer (no external assets).
        parts = [("internal_heading", ("bm-top-1", "Test TOP 1")), *blocks(SOURCE)]
        binary, mime = export("Fiktives Paket", "", "pdf", pdf_parts=parts, number_pages=False)
        self.assertEqual(mime, "application/pdf")
        self.assert_pdf_quotes(binary)

    def test_extreme_quote_depth_is_bounded_and_body_resumes(self):
        depth = MAX_QUOTE_DEPTH + 4
        source = "> " * depth + "Zitierte Textmarke.\n\nNormaler Kontrolltext."
        text_blocks = blocks(source)
        self.assertEqual(text_blocks, [
            (f"quote:{MAX_QUOTE_DEPTH}", "Zitierte Textmarke."),
            ("p", "Normaler Kontrolltext."),
        ])
        binary, _ = export("Test", source, "pdf")
        positions = text_positions(binary, ["Zitierte Textmarke.", "Normaler Kontrolltext."])
        self.assertAlmostEqual(positions["Zitierte Textmarke."][0] - positions["Normaler Kontrolltext."][0],
                               QUOTE_INDENT_PT * MAX_QUOTE_DEPTH, delta=0.5)
        binary, _ = export("Test", source, "docx")
        doc = Document(io.BytesIO(binary))
        self.assertEqual(doc.paragraphs[1].paragraph_format.left_indent.pt,
                         QUOTE_INDENT_PT * MAX_QUOTE_DEPTH)
        self.assertEqual(doc.paragraphs[2].style.name, "Normal")
