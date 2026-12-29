"""Shared Persian text and digit normalization for search and reports."""
from __future__ import annotations

_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def latin_digits(value: object) -> str:
    """Convert Persian and Arabic digits to Latin digits."""
    return ("" if value is None else str(value)).translate(_DIGITS)


def normalize_search_text(value: object) -> str:
    """Normalize digits and Arabic/Persian letters and collapse whitespace."""
    text = latin_digits(value).replace("ي", "ی").replace("ك", "ک").replace("ة", "ه").casefold()
    return " ".join(text.split())
