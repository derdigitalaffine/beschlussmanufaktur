"""Presentation numbering for the authorized agenda, separate from ordering and IDs."""
from collections.abc import Mapping


def _value(item, field):
    return item[field] if isinstance(item, Mapping) else getattr(item, field)


def agenda_numbers(items):
    """Number each visible part independently, in the existing agenda order.

    Callers must filter removed/unauthorized items first. A viewer who only
    sees the public part gets public numbers without evidence of a hidden part.
    """
    visible = sorted(items, key=lambda item: (_value(item, "position"), str(_value(item, "id"))))
    mixed = len({_value(item, "public") for item in visible}) > 1
    counts = {True: 0, False: 0}
    result = {}
    for item in visible:
        public = _value(item, "public")
        counts[public] += 1
        number = counts[public]
        suffix = (" ÖS" if public else " NÖS") if mixed else ""
        result[str(_value(item, "id"))] = {
            "display_number": number, "display_label": f"TOP {number}{suffix}",
        }
    return result


def display_label(item):
    """Use a frozen label; legacy snapshots retain their historical numbering."""
    label = item.get("display_label") if isinstance(item, Mapping) else getattr(item, "display_label", "")
    return label or f"TOP {_value(item, 'position')}"


def grouped_agenda(items):
    groups = {True: [], False: []}
    for item in items:
        groups[_value(item, "public")].append(item)
    return [{"title": "Öffentlicher Teil" if public else "Nichtöffentlicher Teil",
             "items": group} for public, group in groups.items() if group]
