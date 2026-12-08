"""Types of extracted fields, shared by extraction and search (ADR-0019)."""

from datetime import date
from decimal import Decimal
from enum import StrEnum


class FieldType(StrEnum):
    TEXT = "text"
    NUMBER = "number"
    DATE = "date"
    CHOICE = "choice"


type Value = str | Decimal | date
"""A converted value: ``str`` for text and choice fields, ``Decimal`` and ``date`` otherwise."""
