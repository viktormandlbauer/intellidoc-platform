"""``LanguageDetector`` with Lingua (ADR-0009): German, English, or ``simple`` for anything else."""

from lingua import Language, LanguageDetectorBuilder

from intellidoc_platform.domain.documents import TextSearchConfig

# A language is taken only if Lingua is at least this confident; otherwise ``simple``.
MIN_CONFIDENCE = 0.6
# Shorter texts carry too little signal to decide.
MIN_LETTERS = 20

_CONFIGS = {Language.GERMAN: TextSearchConfig.GERMAN, Language.ENGLISH: TextSearchConfig.ENGLISH}
# Detected as well, so that text in these languages is not mistaken for German or English.
_OTHERS = (
    Language.DUTCH,
    Language.FRENCH,
    Language.ITALIAN,
    Language.POLISH,
    Language.PORTUGUESE,
    Language.SPANISH,
)


class LinguaLanguageDetector:
    def __init__(self) -> None:
        self._detector = (
            LanguageDetectorBuilder.from_languages(*_CONFIGS, *_OTHERS)
            .with_preloaded_language_models()
            .build()
        )

    def detect(self, text: str) -> TextSearchConfig:
        if sum(c.isalpha() for c in text) < MIN_LETTERS:
            return TextSearchConfig.SIMPLE
        best = max(self._detector.compute_language_confidence_values(text), key=lambda v: v.value)
        if best.value < MIN_CONFIDENCE:
            return TextSearchConfig.SIMPLE
        return _CONFIGS.get(best.language, TextSearchConfig.SIMPLE)
