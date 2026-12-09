"""Which language model serves answers and extraction (ADR-0010, ADR-0021).

Each purpose has its own system-wide setting with the value ``local`` or ``external``; a Global
Admin changes them independently (REQ-ANS-5, REQ-EXT-10).
"""

from enum import StrEnum


class ModelProvider(StrEnum):
    """The value of a provider setting."""

    LOCAL = "local"
    EXTERNAL = "external"


ANSWER_PROVIDER_SETTING = "answer_provider"
EXTRACTION_PROVIDER_SETTING = "extraction_provider"
PROVIDER_SETTINGS = (ANSWER_PROVIDER_SETTING, EXTRACTION_PROVIDER_SETTING)
