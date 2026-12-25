"""Cleaning a text typed in a form."""

from __future__ import annotations

import unicodedata


def clean_text(text: str) -> str:
    """Remove control characters and collapse whitespace."""
    return " ".join("".join(c for c in text if unicodedata.category(c)[0] != "C").split())
