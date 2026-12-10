import hashlib
import io
from datetime import datetime
from uuid import uuid4

from django.test import SimpleTestCase
from pypdf import PdfReader
from reportlab.lib.units import mm

from .invitation_packets import packet


def agenda(number, position, public, title, *, linked=False):
    return {"id": str(uuid4()), "position": position, "public": public,
            "display_number": number, "display_label": f"TOP {number}" + (" ÖS" if public else " NÖS"),
            "title": title, "markdown": f"Text zu {title}",
            "template": {"id": str(uuid4()), "number": "2027/01", "subject": "Querung am Rathaus",
                         "version": 1, "markdown": "Fiktive Vorlage.", "attachments": []} if linked else None}


def invitation():
    return {
        "title": "Sitzung des Beispielrates", "organization": "Verbandsgemeinde Musterbach",
        "committee": "Beispielrat", "location": "Sitzungssaal, Musterstraße 1",
        "starts_at": datetime.fromisoformat("2027-01-19T18:00+01:00").isoformat(),
        "ends_at": datetime.fromisoformat("2027-01-19T20:00+01:00").isoformat(),
        "letter": {"layout": "din5008-b", "issued_on": "2027-01-13", "revision": 1,
                   "shortened": True, "chair_name": "Mara Beispiel", "recipient_name": "Nora Muster"},
        "items": [agenda(1, 1, True, "Öffentlicher Schulweg", linked=True),
                  agenda(1, 2, False, "Personalangelegenheit")],
    }


class DinInvitationTests(SimpleTestCase):
    def test_letter_uses_a4_named_address_block_and_separate_agenda(self):
        reader = PdfReader(io.BytesIO(packet(invitation())))
        self.assertEqual(len(reader.pages), 2)
        cover = reader.pages[0]
        self.assertAlmostEqual(float(cover.mediabox.width) / mm, 210, places=2)
        self.assertAlmostEqual(float(cover.mediabox.height) / mm, 297, places=2)
        text_positions = {}
        cover.extract_text(visitor_text=lambda text, cm, tm, *args:
                           text_positions.update({text.strip(): (cm[4] / mm, cm[5] / mm)})
                           if text.strip() else None)
        self.assertAlmostEqual(text_positions["Nora Muster"][0], 20, places=2)
        self.assertAlmostEqual(text_positions["Ausgestellt am"][0], 125, places=2)
        self.assertAlmostEqual(text_positions["Einladung zur Sitzung"][0], 25, places=2)
        self.assertNotIn("TOP 1", cover.extract_text())
        self.assertIn("Hinweis zur verkürzten Einladungsfrist", cover.extract_text())
        self.assertIn("Seite 1 / 2", cover.extract_text())
        indexed = reader.pages[1].extract_text()
        self.assertIn("TOP 1 ÖS · Öffentlicher Schulweg", indexed)
        self.assertIn("TOP 1 NÖS · Personalangelegenheit", indexed)
        self.assertIn("Vorlage zu TOP 1 ÖS", indexed)
        links = [item.get_object()["/Dest"] for item in reader.pages[1]["/Annots"]]
        self.assertEqual(len(links), 3)
        self.assertEqual({link[0] for link in links}, {reader.pages[1].indirect_reference})
        self.assertEqual(len({link[3] for link in links}), 3, "All destinations differ vertically")

    def test_attachment_page_references_include_letter_offset(self):
        data = invitation()
        raw = b"Fiktive Anlage"
        data["items"][0]["template"]["attachments"].append({
            "id": str(uuid4()), "digest": hashlib.sha256(raw).hexdigest(),
            "name": "Bauplan.txt", "media_type": "text/plain", "checked": True,
        })
        reader = PdfReader(io.BytesIO(packet(data, asset_loader=lambda asset: raw)))
        self.assertEqual(len(reader.pages), 3)
        self.assertIn("Bauplan.txt · Seiten 3–3", reader.pages[1].extract_text())
        self.assertIn("Fiktive Anlage", reader.pages[2].extract_text())
        for index, page in enumerate(reader.pages, 1):
            self.assertIn(f"Seite {index} / 3", page.extract_text())

    def test_previous_letter_layout_never_invents_address_or_din_first_page(self):
        data = invitation()
        data["letter"].pop("layout")
        for item in data["items"]:
            item.pop("display_number")
            item.pop("display_label")
        reader = PdfReader(io.BytesIO(packet(data)))
        self.assertIn("Einladung zur Sitzung", reader.pages[0].extract_text())
        self.assertIn("Tagesordnung", reader.pages[0].extract_text())
        self.assertNotIn("Elektronische Ausfertigung", reader.pages[0].extract_text())
        self.assertNotIn("Nora Muster", reader.pages[0].extract_text())
        self.assertNotIn("TOP 1 NÖS", reader.pages[0].extract_text())
