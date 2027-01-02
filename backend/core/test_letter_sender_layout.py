from io import BytesIO
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from pypdf import PdfReader
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph

from .letter_layout import LetterDocument, LetterParagraph, render_din_letter
from .test_meetings import MeetingFixture


class LetterSenderGeometryTests(SimpleTestCase):
    def letter(self, sender):
        return LetterDocument(
            sender=sender, addressee=("Muster Person",), delivery_label="Elektronische Ausfertigung",
            info=(("Ausgestellt am", "01.01.2027"), ("Gremium", "Testrat")),
            subject="Einladung zur Sitzung", context_title="Fiktive Sitzung", greeting="Guten Tag,",
            body=(LetterParagraph("Termin: 10.01.2027, 10:00 Uhr", strong=True),),
            closing="Mit freundlichen Grüßen", signer="Mara Muster", signer_role="Vorsitz",
            enclosures=("Tagesordnung und Sitzungsunterlagen",),
        )

    def render_and_measure(self, sender):
        boxes = []
        original = Paragraph.drawOn

        def record(paragraph, canvas, x, y, *args, **kwargs):
            if paragraph.getPlainText() == sender and abs(x / mm - 25) < 0.01:
                boxes.append((y / mm, (y + paragraph.height) / mm, paragraph.style.fontSize))
            return original(paragraph, canvas, x, y, *args, **kwargs)

        with patch.object(Paragraph, "drawOn", autospec=True, side_effect=record):
            binary = render_din_letter(self.letter(sender))
        self.assertEqual(len(boxes), 1)
        bottom, top, size = boxes[0]
        self.assertAlmostEqual(A4[1] / mm - top, 16, delta=0.01)
        self.assertLessEqual(A4[1] / mm - bottom, 40 + 0.01)
        self.assertGreaterEqual(size, 10)
        reader = PdfReader(BytesIO(binary))
        self.assertEqual(len(reader.pages), 1)
        text = reader.pages[0].extract_text()
        self.assertIn("Muster Person", text)
        self.assertIn("Einladung zur Sitzung", text)
        self.assertIn("Mara Muster", text)
        return size, text

    def test_short_sender_keeps_original_typography_and_long_sender_fits(self):
        size, text = self.render_and_measure("Musterverband")
        self.assertEqual(size, 17)
        self.assertEqual(text.count("Musterverband"), 2)
        long_sender = "W" * 200
        # Demonstrate the original fixed font's actual ReportLab height:
        # the previous banner crossed the start of the address zone.
        old = Paragraph(long_sender, ParagraphStyle("old-banner", fontName="Helvetica-Bold",
                        fontSize=17, leading=21, splitLongWords=True))
        _, old_height = old.wrap(170 * mm, A4[1])
        self.assertGreater(16 + old_height / mm, 45)
        size, text = self.render_and_measure(long_sender)
        self.assertLess(size, 17)
        self.assertEqual(text.count("W"), len(long_sender))

        sender = ("Musterverwaltung Gemeindeverbund " * 7)[:200].rstrip()
        _, text = self.render_and_measure(sender)
        self.assertIn(sender, " ".join(text.split()))

    def test_unrepresentable_sender_is_rejected_not_truncated(self):
        with self.assertRaisesMessage(ValidationError, "vollständige Absenderbezeichnung"):
            render_din_letter(self.letter("W" * 2000))


class LetterSenderHTTPTests(MeetingFixture, TestCase):
    def test_frozen_long_sender_is_preserved_in_standalone_letter_and_cover(self):
        name = "W" * 200
        self.org.name = name
        self.org.save(update_fields=["name"])
        self.item()
        invitation = self.invite()
        self.assertEqual(invitation.snapshot["organization"], name)
        single = self.client.get(reverse("meeting_invitation_download", args=[invitation.pk, "anschreiben"]))
        combined = self.client.get(reverse("meeting_invitation_download", args=[invitation.pk, "pdf"]))
        self.assertEqual(single.status_code, 200)
        self.assertEqual(combined.status_code, 200)
        single_reader = PdfReader(BytesIO(single.content))
        packet_reader = PdfReader(BytesIO(combined.content))
        self.assertEqual(len(single_reader.pages), 1)
        self.assertGreaterEqual(len(packet_reader.pages), 2)
        text = single_reader.pages[0].extract_text()
        cover = packet_reader.pages[0].extract_text()
        self.assertEqual(text.strip(), cover.split("Seite 1 /")[0].strip())
        self.assertEqual(text.count("W"), len(name))
        self.assertIn("Einladung zur Sitzung", text)
        self.assertIn("Sitzungsort: Rathaus", text)
