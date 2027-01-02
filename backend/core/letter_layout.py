"""Shared document fields and a network-free DIN 5008 Form B PDF renderer."""

from dataclasses import dataclass
from html import escape
from io import BytesIO

from django.core.exceptions import ValidationError
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph

from .pdf_presentation import document_canvas

DIN_FORM_B = "din5008-b"
_INK = HexColor("#192b3a")
_NAVY = HexColor("#003762")
_MUTED = HexColor("#4b6071")


@dataclass(frozen=True)
class LetterParagraph:
    text: str
    strong: bool = False


@dataclass(frozen=True)
class LetterDocument:
    sender: str
    addressee: tuple[str, ...]
    delivery_label: str
    info: tuple[tuple[str, str], ...]
    subject: str
    context_title: str
    greeting: str
    body: tuple[LetterParagraph, ...]
    closing: str
    signer: str
    signer_role: str
    enclosures: tuple[str, ...] = ()


def render_din_letter(document: LetterDocument):
    """Draw the stable brief fields, without interpreting meeting data or templates."""
    out = BytesIO()
    page = document_canvas(out, pagesize=A4, pageCompression=1)
    _, height = A4
    page.setTitle(' · '.join(word for word in (document.subject, document.context_title) if word))

    def draw(text, left, top, max_width, *, size=11, leading=14, bold=False, ink=_INK, until=None):
        style = ParagraphStyle("letter", fontName="Helvetica-Bold" if bold else "Helvetica",
                               fontSize=size, leading=leading, textColor=ink, splitLongWords=True)
        line = Paragraph(escape(text).replace("\n", "<br/>"), style)
        _, used = line.wrap(max_width * mm, height)
        end = top + used / mm
        if until is not None and end > until:
            return None
        line.drawOn(page, left * mm, height - top * mm - used)
        return end

    # Text at 25 mm; Form B address zone at 20 mm / 45 mm.
    # Reserve the address zone beginning at 45 mm. Keep the full
    # organization's label rather than allowing a tall banner to overlap it.
    for font_size, leading in ((17, 21), (15, 18), (13, 16), (11, 14), (10, 13)):
        if draw(document.sender, 25, 16, 170, size=font_size, leading=leading,
                bold=True, ink=_NAVY, until=40) is not None:
            break
    else:
        raise ValidationError("Die vollständige Absenderbezeichnung passt nicht in den Briefkopf.")
    draw(document.sender, 20, 45, 85, size=8, leading=10, ink=_MUTED, until=52)
    if document.delivery_label:
        draw(document.delivery_label, 20, 53, 85, size=8, leading=10, ink=_MUTED)
    recipient = "\n".join(document.addressee)
    name_in_window = draw(recipient, 20, 62, 85, size=11, leading=14, bold=True, until=90)
    if name_in_window is None:
        # Keep the full label legible in the main area when the window is too short.
        draw("Persönliches Schreiben", 20, 62, 85, bold=True)

    info_top = 50
    for label, value in document.info:
        if not value:
            continue
        info_top = draw(label, 125, info_top, 72, size=9, leading=11, bold=True, ink=_NAVY)
        info_top = draw(value, 125, info_top, 72, size=10, leading=13) + 3

    top = draw(document.subject, 25, max(99, info_top + 5), 165, size=13, leading=16, bold=True, ink=_NAVY)
    if document.context_title:
        top = draw(document.context_title, 25, top + 1, 165, size=12, leading=15, bold=True)
    top += 10
    if name_in_window is None:
        top = draw(recipient, 25, top - 4, 165, bold=True) + 5
    top = draw(document.greeting, 25, top, 165) + 4
    for paragraph in document.body:
        top = draw(paragraph.text, 25, top, 165, bold=paragraph.strong) + 4
    top = draw(document.closing, 25, top, 165) + 8
    if document.signer:
        top = draw(document.signer, 25, top, 165, bold=True)
    if document.signer_role:
        top = draw(document.signer_role, 25, top, 165) + 8
    if document.enclosures:
        top = draw("Anlage" if len(document.enclosures) == 1 else "Anlagen", 25, top, 165,
                   size=10, leading=13, bold=True)
        for enclosure in document.enclosures:
            top = draw(enclosure, 25, top, 165, size=10, leading=13)
    if top > 276:
        raise ValidationError("Das Anschreiben passt mit diesen Angaben nicht auf eine Seite.")
    page.setStrokeColor(_MUTED)
    page.setLineWidth(0.35)
    for position in (87, 192):
        page.line(4 * mm, height - position * mm, 8 * mm, height - position * mm)
    page.showPage()
    page.save()
    return out.getvalue()
