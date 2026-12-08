"""Record class inheritance and the live-matter selection guard."""

from __future__ import annotations

from app.core.errors import ValidationFailed
from app.domain.enums import RECORD_CLASS_LABELS


def inherit_record_class(child, parent) -> str:
    value = getattr(parent, "record_class", None) if parent is not None else None
    if value and hasattr(child, "record_class"):
        child.record_class = value
    return getattr(child, "record_class", "live")


def guard_usable_on_matter(matter, item, *, field: str, name: str) -> None:
    if matter is None or item is None:
        return
    matter_class = getattr(matter, "record_class", "live")
    item_class = getattr(item, "record_class", "live")
    if matter_class == "live" and item_class != "live":
        label = RECORD_CLASS_LABELS.get(item_class, item_class)
        raise ValidationFailed(
            "This record cannot be used on a live matter.",
            {field: f"{name} is marked {label} and cannot be used on a live matter."},
        )
