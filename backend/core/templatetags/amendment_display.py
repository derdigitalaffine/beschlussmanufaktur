"""Presentation only: every already-visible amendment value remains legible."""
import json

from django import template

register = template.Library()

# Order and field labels follow the existing AmendmentForm payload.
FIELD_LABELS = {
    "title": "Neuer / berichtigter Titel",
    "public_title": "Bekanntmachungstitel",
    "public": "Öffentlicher Gegenstand (gespeicherte Angabe)",
    "position": "Reihenfolge im Sitzungsteil",
    "markdown": "Unterlage zu neuem Gegenstand (Markdown-Text)",
    "item_id": "Betroffener TOP (gespeicherte ID)",
    "template_id": "Zusätzliche Vorlagenfassung (gespeicherte ID)",
    "starts_at": "Neuer Beginn (gespeicherte Zeit)",
    "ends_at": "Neues Ende (gespeicherte Zeit)",
}


def display_value(value):
    if value is None:
        return "Nicht erfasst (null)"
    if isinstance(value, bool):
        return "Ja" if value else "Nein"
    if isinstance(value, str):
        return value if value else "Leerer Text"
    # JSON values, including unknown historical objects/arrays, remain complete.
    return json.dumps(value, ensure_ascii=False, indent=2)


@register.filter
def amendment_rows(payload):
    """Pure display projection; no model access or new disclosure."""
    if not isinstance(payload, dict) or not payload:
        return [{"label": "Gespeicherte Änderung", "value": display_value(payload)}]
    rows = [
        {"label": label, "value": display_value(payload[key])}
        for key, label in FIELD_LABELS.items() if key in payload
    ]
    rows.extend(
        {"label": "Gespeichertes Feld: " + key, "value": display_value(value)}
        for key, value in payload.items() if key not in FIELD_LABELS
    )
    return rows
