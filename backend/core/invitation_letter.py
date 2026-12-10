"""A4 invitation letter in the DIN 5008 Form B layout, drawn without network assets."""

from html import escape
from io import BytesIO

from django.core.exceptions import ValidationError
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph

LETTER_LAYOUT = "din5008-b"
_INK = HexColor("#192b3a")
_NAVY = HexColor("#003762")
_MUTED = HexColor("#4b6071")


def render_invitation_letter(data, when, issued_on):
    """Render a one-page cover from frozen data, with no manufactured postal address."""
    out = BytesIO()
    page = canvas.Canvas(out, pagesize=A4, pageCompression=1)
    width, height = A4
    letter = data["letter"]
    page.setTitle("Einladung zur Sitzung")

    def draw(text, left, top, max_width, *, size=11, leading=14, bold=False, ink=_INK, until=None):
        style = ParagraphStyle("letter", fontName="Helvetica-Bold" if bold else "Helvetica",
                               fontSize=size, leading=leading, textColor=ink, splitLongWords=True)
        line = Paragraph(escape(text), style)
        _, used = line.wrap(max_width * mm, height)
        end = top + used / mm
        if until is not None and end > until:
            return None
        line.drawOn(page, left * mm, height - top * mm - used)
        return end

    # Text starts at 25 mm. Form B address block starts at 20 mm / 45 mm;
    # after its 5 mm sender zone, leave room for the eventual addressee.
    draw(data["organization"], 25, 16, 170, size=17, leading=21, bold=True, ink=_NAVY)
    draw(data["organization"], 20, 45, 85, size=8, leading=10, ink=_MUTED, until=52)
    draw("Elektronische Ausfertigung", 20, 53, 85, size=8, leading=10, ink=_MUTED)
    recipient = letter.get("recipient_name", "").strip()
    window_recipient = recipient or "An die zu dieser Sitzung eingeladenen Personen"
    name_in_window = draw(window_recipient, 20, 62, 85, size=11, leading=14,
                          bold=bool(recipient), until=90)
    if name_in_window is None:
        # Keep the full name legible below the window rather than shrinking
        # type below the letter size or letting it overlap another field.
        draw("Persönliche Einladung", 20, 62, 85, bold=True)

    top = draw("Ausgestellt am", 125, 50, 72, size=9, leading=11, bold=True, ink=_NAVY)
    top = draw(issued_on, 125, top, 72, size=11, leading=14) + 4
    top = draw("Gremium", 125, top, 72, size=9, leading=11, bold=True, ink=_NAVY)
    top = draw(data["committee"], 125, top, 72, size=10, leading=13) + 4
    top = draw("Versandstand", 125, top, 72, size=9, leading=11, bold=True, ink=_NAVY)
    top = draw(f"Fassung {letter['revision']}", 125, top, 72, size=10, leading=13)

    top = max(99, top + 8)
    subject = "Einladung zur Sitzung" if letter["revision"] == 1 else "Einladung zur Sitzung · aktualisierte Fassung"
    top = draw(subject, 25, top, 165, size=13, leading=16, bold=True, ink=_NAVY)
    top = draw(data["title"], 25, top + 1, 165, size=12, leading=15, bold=True) + 10
    if name_in_window is None:
        top = draw(recipient, 25, top - 4, 165, bold=True) + 5
    top = draw("Guten Tag,", 25, top, 165) + 4
    top = draw("hiermit lade ich Sie zu folgender Sitzung ein:", 25, top, 165) + 5
    top = draw(f"Termin: {when}", 25, top, 165, bold=True) + 2
    top = draw(f"Sitzungsort: {data['location']}", 25, top, 165, bold=True) + 5
    if letter["shortened"]:
        top = draw("Hinweis zur verkürzten Einladungsfrist", 25, top, 165, bold=True) + 1
        top = draw("Wegen Dringlichkeit wird die Einladungsfrist verkürzt (§ 34 Abs. 3 GemO Rheinland-Pfalz).",
                   25, top, 165) + 5
    top = draw("Die beigefügte Tagesordnung ist Bestandteil dieses Anschreibens.", 25, top, 165) + 8
    top = draw("Mit freundlichen Grüßen", 25, top, 165) + 8
    if letter["chair_name"]:
        top = draw(letter["chair_name"], 25, top, 165, bold=True)
    top = draw("Vorsitz des Gremiums", 25, top, 165) + 8
    top = draw("Anlage", 25, top, 165, size=10, leading=13, bold=True)
    top = draw("Tagesordnung und Sitzungsunterlagen", 25, top, 165, size=10, leading=13)
    if top > 276:
        raise ValidationError("Das Anschreiben passt mit diesen Angaben nicht auf eine Seite.")
    page.setStrokeColor(_MUTED)
    page.setLineWidth(0.35)
    for position in (87, 192):
        page.line(4 * mm, height - position * mm, 8 * mm, height - position * mm)
    page.showPage()
    page.save()
    return out.getvalue()
