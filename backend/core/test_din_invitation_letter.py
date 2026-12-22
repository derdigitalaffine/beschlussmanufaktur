import hashlib
import io
from datetime import datetime
from uuid import uuid4

from django.test import SimpleTestCase
from pypdf import PdfReader
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

from .invitation_packets import letter_pdf, packet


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
    def test_viewer_bookmarks_point_to_the_same_sections_as_the_table_of_contents(self):
        data = invitation()
        data["items"][0]["markdown"] = "\n\n".join(f"Fiktiver Absatz {n}." for n in range(90))
        reader = PdfReader(io.BytesIO(packet(data)))
        self.assertEqual(reader.root_object["/Lang"], "de-DE")
        self.assertEqual(reader.metadata.title, data["title"])
        self.assertIs(reader.root_object["/ViewerPreferences"]["/DisplayDocTitle"].value, True)
        bookmarks = reader.outline
        self.assertEqual([entry.title for entry in bookmarks], [
            "Anschreiben", "Tagesordnung", "TOP 1 ÖS · Öffentlicher Schulweg",
            "Vorlage zu TOP 1 ÖS · Querung am Rathaus", "TOP 1 NÖS · Personalangelegenheit",
        ])
        self.assertEqual([reader.get_destination_page_number(entry) for entry in bookmarks[:2]], [0, 1])
        links = [annotation.get_object()["/Dest"] for annotation in reader.pages[1]["/Annots"]]
        self.assertEqual(len(links), 3)
        for bookmark, link in zip(bookmarks[2:], links, strict=True):
            page = reader.pages[reader.get_destination_page_number(bookmark)]
            self.assertEqual(page.indirect_reference, link[0])
            self.assertAlmostEqual(float(bookmark.top), float(link[3]), places=3)
        self.assertGreater(reader.get_destination_page_number(bookmarks[3]), 1)

    def test_standalone_letter_uses_session_title_and_language_without_recipient_metadata(self):
        data = invitation()
        reader = PdfReader(io.BytesIO(letter_pdf(data)))
        self.assertEqual(reader.root_object["/Lang"], "de-DE")
        self.assertIs(reader.root_object["/ViewerPreferences"]["/DisplayDocTitle"].value, True)
        self.assertEqual(reader.metadata.title, "Einladung zur Sitzung · Sitzung des Beispielrates")
        self.assertNotIn(data["letter"]["recipient_name"], repr(reader.metadata))
        self.assertIn(data["letter"]["recipient_name"], reader.pages[0].extract_text())

    def test_only_the_application_bookmarks_survive_packet_assembly(self):
        data = invitation()
        raw_file = io.BytesIO()
        attachment = canvas.Canvas(raw_file, lang='en-US')
        attachment.setTitle('Fremder Anlagentitel')
        attachment.setViewerPreference('DisplayDocTitle', 'false')
        attachment.bookmarkPage("attachment")
        attachment.addOutlineEntry("Fremdes Anlagen-Lesezeichen", "attachment")
        attachment.drawString(40, 750, "Fiktiver Bauplan")
        attachment.save()
        raw = raw_file.getvalue()
        self.assertEqual(PdfReader(io.BytesIO(raw)).outline[0].title, "Fremdes Anlagen-Lesezeichen")
        data["items"][0]["template"]["attachments"].append({
            "id": str(uuid4()), "digest": hashlib.sha256(raw).hexdigest(),
            "name": "Bauplan.pdf", "media_type": "application/pdf", "checked": True,
        })
        reader = PdfReader(io.BytesIO(packet(data, asset_loader=lambda asset: raw)))
        self.assertEqual(len(reader.outline), 5)
        self.assertNotIn("Fremdes Anlagen-Lesezeichen", [entry.title for entry in reader.outline])
        self.assertIn("Fiktiver Bauplan", reader.pages[-1].extract_text())
        self.assertEqual(reader.root_object["/Lang"], "de-DE")
        self.assertEqual(reader.metadata.title, data["title"])
        self.assertIs(reader.root_object["/ViewerPreferences"]["/DisplayDocTitle"].value, True)
        self.assertFalse(any(key in reader.root_object for key in ("/OpenAction", "/AA", "/Names", "/StructTreeRoot")))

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

    def test_visual_annexes_keep_their_own_bottom_edge(self):
        from PIL import Image
        from .invitation_packets import attachment_pdf

        data = invitation()
        raw_file = io.BytesIO()
        source = canvas.Canvas(raw_file, pagesize=(300, 240))
        source.drawString(20, 180, "Fiktiver Originalplan")
        source.drawString(20, 22, "Revisionsstand der Anlage")
        source.showPage()
        source.setFillColorRGB(0.2, 0.4, 0.6)
        source.rect(0, 0, 300, 38, fill=1, stroke=0)
        source.save()
        raw_image = io.BytesIO()
        Image.new("RGB", (300, 240), "#003762").save(raw_image, "PNG")
        attachments = [
            ("Plan.pdf", "application/pdf", raw_file.getvalue()),
            ("Bild.png", "image/png", raw_image.getvalue()),
        ]
        for name, media, blob in attachments:
            data["items"][0]["template"]["attachments"].append({
                "id": str(uuid4()), "digest": hashlib.sha256(blob).hexdigest(),
                "name": name, "media_type": media, "checked": True,
            })
        by_name = {name: blob for name, _, blob in attachments}
        reader = PdfReader(io.BytesIO(packet(data, asset_loader=lambda asset: by_name[asset["name"]])))
        self.assertEqual(len(reader.pages), 5)
        self.assertEqual(reader.page_labels, ["1", "2", "3", "4", "5"])
        agenda_text = reader.pages[1].extract_text()
        self.assertIn("Plan.pdf · Seiten 3–4", agenda_text)
        self.assertIn("Bild.png · Seiten 5–5", agenda_text)
        self.assertIn("Seite 2 / 5", agenda_text)
        expected = [page for name, media, blob in attachments
                    for page in PdfReader(io.BytesIO(attachment_pdf(blob, name, media))).pages]
        for original, assembled in zip(expected, reader.pages[2:], strict=True):
            self.assertEqual(original.mediabox, assembled.mediabox)
            self.assertEqual(original.get_contents().get_data(), assembled.get_contents().get_data())
        self.assertIn("Revisionsstand der Anlage", reader.pages[2].extract_text())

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
        self.assertEqual(reader.outline[0].title, "Tagesordnung")
        self.assertEqual(reader.get_destination_page_number(reader.outline[0]), 0)
