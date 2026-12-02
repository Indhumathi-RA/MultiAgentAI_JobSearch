from __future__ import annotations

import re

from sqlalchemy import or_
from sqlalchemy.sql.elements import ColumnElement

from config import JOB_REGION

_REGION_ALIASES = {
    "hong kong": ("hong kong", "hong-kong", "hong_kong", "hk"),
}


def extract_location(text: str) -> str | None:
    for line in text.splitlines():
        label, separator, value = line.partition(":")
        if separator and label.strip().casefold() == "location":
            normalized = value.strip()
            return normalized[:200] or None
    return None


def location_matches_region(location: str | None) -> bool:
    if not location or not JOB_REGION:
        return False
    normalized_region = JOB_REGION.casefold()
    aliases = _REGION_ALIASES.get(normalized_region, (normalized_region,))
    return any(
        re.search(rf"(?<![a-z]){re.escape(alias)}(?![a-z])", location.casefold())
        for alias in aliases
    )


def region_filter(column: ColumnElement[str | None]) -> ColumnElement[bool]:
    if JOB_REGION.casefold() == "hong kong":
        return or_(
            column.ilike("%hong kong%"),
            column.ilike("%hong-kong%"),
            column.ilike("%hong_kong%"),
            column.ilike("hk"),
            column.ilike("hk-%"),
            column.ilike("hk %"),
            column.ilike("hk,%"),
            column.ilike("hk/%"),
            column.ilike("% hk"),
            column.ilike("% hk %"),
            column.ilike("% hk,%"),
            column.ilike("% hk-%"),
            column.ilike("% hk/%"),
            column.ilike("%-hk"),
            column.ilike("%-hk-%"),
            column.ilike("%-hk %"),
            column.ilike("%-hk,%"),
        )
    return column.ilike(f"%{JOB_REGION}%")
