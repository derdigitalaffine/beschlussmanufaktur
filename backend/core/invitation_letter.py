"""Map a frozen invitation or a non-binding preview to the shared brief fields."""

from datetime import date

from django.utils import timezone
from django.utils.dateparse import parse_datetime

from .letter_layout import DIN_FORM_B, LetterDocument, LetterParagraph, render_din_letter

LETTER_LAYOUT = DIN_FORM_B


def _offset_label(value):
    offset = value.strftime("%z")
    seconds = f":{offset[5:]}" if len(offset) > 5 else ""
    return f"UTC{offset[:3]}:{offset[3:5]}{seconds}"


def _ambiguous_local_time(value):
    # The repeated wall-clock hour has two possible UTC offsets.
    return value.utcoffset() != value.replace(fold=1 - value.fold).utcoffset()


def invitation_time(data):
    when = data["starts_at"]
    try:
        starts_at, ends_at = parse_datetime(when), parse_datetime(data.get("ends_at", ""))
        if starts_at and timezone.is_aware(starts_at):
            start = timezone.localtime(starts_at)
            when = start.strftime("%d.%m.%Y, %H:%M")
            if ends_at and timezone.is_aware(ends_at):
                end = timezone.localtime(ends_at)
                end_label = end.strftime("%H:%M" if end.date() == start.date() else "%d.%m.%Y, %H:%M")
                if (start.utcoffset() != end.utcoffset()
                        or _ambiguous_local_time(start) or _ambiguous_local_time(end)):
                    return f"{when} Uhr ({_offset_label(start)}) bis {end_label} Uhr ({_offset_label(end)})"
                when += " bis " + end_label
            elif _ambiguous_local_time(start):
                return f"{when} Uhr ({_offset_label(start)})"
            when += " Uhr"
    except (TypeError, ValueError, OverflowError):
        pass  # Least transform older copies without reliable timezone metadata.
    return when


def invitation_document(data):
    when = invitation_time(data)
    letter = data["letter"]
    edition = letter["revision"]
    title = "Einladung zur Sitzung" if edition == 1 else "Einladung zur Sitzung · aktualisierte Fassung"
    recipient = letter.get("recipient_name", "").strip()
    body = [
        LetterParagraph("hiermit lade ich Sie zu folgender Sitzung ein:"),
        LetterParagraph(f"Termin: {when}", strong=True),
        LetterParagraph(f"Sitzungsort: {data['location']}", strong=True),
    ]
    if letter["shortened"]:
        body.extend((
            LetterParagraph("Hinweis zur verkürzten Einladungsfrist", strong=True),
            LetterParagraph("Wegen Dringlichkeit wird die Einladungsfrist verkürzt (§ 34 Abs. 3 GemO Rheinland-Pfalz)."),
        ))
    body.append(LetterParagraph("Die beigefügte Tagesordnung ist Bestandteil dieses Anschreibens."))
    return LetterDocument(
        sender=data["organization"],
        addressee=(recipient or "An die zu dieser Sitzung eingeladenen Personen",),
        delivery_label="Elektronische Ausfertigung",
        info=(("Ausgestellt am", date.fromisoformat(letter["issued_on"]).strftime("%d.%m.%Y")),
              ("Gremium", data["committee"]), ("Versandstand", f"Fassung {edition}")),
        subject=title, context_title=data["title"], greeting="Guten Tag,", body=tuple(body),
        closing="Mit freundlichen Grüßen", signer=letter["chair_name"], signer_role="Vorsitz des Gremiums",
        enclosures=("Tagesordnung und Sitzungsunterlagen",),
    )


def render_invitation_letter(data):
    return render_din_letter(invitation_document(data))
