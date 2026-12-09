"""In-memory adapters of the answer path for unit and contract tests (ADR-0010)."""

import threading
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from uuid import UUID

from intellidoc_platform.application.ports import AnswerModelFailed, StoredSetting
from intellidoc_platform.domain.answers import Prompt
from intellidoc_platform.domain.providers import PROVIDER_SETTINGS, ModelProvider

MIGRATED_AT = datetime(2026, 1, 1, tzinfo=UTC)

ALLOWED_VALUES = {name: frozenset(p.value for p in ModelProvider) for name in PROVIDER_SETTINGS}
"""Values the store allows per setting, as the check constraint of the PostgreSQL table."""


class InMemorySystemSettings:
    """The settings after the migrations: every provider setting is ``local``, set by nobody.

    ``available = False`` simulates a store that can be neither read nor written.
    """

    def __init__(self) -> None:
        self.values: dict[str, str] = {
            name: ModelProvider.LOCAL.value for name in PROVIDER_SETTINGS
        }
        self.changes: dict[str, tuple[UUID | None, datetime]] = {}
        """Who changed a setting last and when; the migration's default if missing."""
        self.available = True
        self.reads = 0

    def get(self, name: str) -> str | None:
        self.reads += 1
        if not self.available:
            raise ConnectionError("simulated database failure")
        return self.values.get(name)

    def read(self, name: str) -> StoredSetting | None:
        value = self.get(name)
        if value is None:
            return None
        updated_by, updated_at = self.changes.get(name, (None, MIGRATED_AT))
        return StoredSetting(value=value, updated_by=updated_by, updated_at=updated_at)

    def put(self, name: str, value: str, *, updated_by: UUID, updated_at: datetime) -> None:
        if not self.available:
            raise ConnectionError("simulated database failure")
        allowed = ALLOWED_VALUES.get(name)
        if allowed is not None and value not in allowed:
            raise ValueError(f"{value!r} is not allowed for {name}")
        self.values[name] = value
        self.changes[name] = (updated_by, updated_at)


def cite_first_passage(prompt: Prompt) -> str:
    """A reply as a model would give it: a statement from passage [1], cited."""
    words = prompt.passages[0].text.split()
    return "According to the documents: " + " ".join(words[:20]) + " [1]"


class RecordingAnswerModel:
    """Records every prompt it gets and answers with ``reply`` (ADR-0010 confirmation: a
    recording adapter shows which passages were sent).

    ``available = False`` simulates an unreachable model, ``times_out = True`` one that does not
    answer in time; so does a ``timeout`` below ``latency``, the time a reply is assumed to take.
    While ``hold`` is cleared, ``generate`` blocks until it is set, so a test can keep requests
    in flight. The reply is cut to ``max_tokens`` words.
    """

    def __init__(self, reply: Callable[[Prompt], str] = cite_first_passage) -> None:
        self.reply = reply
        self.prompts: list[Prompt] = []
        self.calls: list[tuple[int, float]] = []
        """``(max_tokens, timeout)`` of every call."""
        self.available = True
        self.times_out = False
        self.latency = 0.01
        self.hold = threading.Event()
        self.hold.set()
        self.waiting = threading.Semaphore(0)
        """Released once for every call that starts waiting on ``hold``."""
        self.fail_after_pieces: int | None = None
        self._lock = threading.Lock()

    def generate(self, prompt: Prompt, *, max_tokens: int, timeout: float) -> str:
        with self._lock:
            self.prompts.append(prompt)
            self.calls.append((max_tokens, timeout))
        if not self.hold.is_set():
            self.waiting.release()
            self.hold.wait()
        if not self.available:
            raise AnswerModelFailed("The answer model cannot be reached (ConnectError).")
        if self.times_out or timeout < self.latency:
            raise AnswerModelFailed("timeout")
        text = " ".join(self.reply(prompt).split()[:max_tokens])
        if not text:
            raise AnswerModelFailed("The answer model sent no answer text.")
        return text

    def stream(self, prompt: Prompt, *, max_tokens: int, timeout: float) -> Iterator[str]:
        """The reply of ``generate``, one word per piece; after ``fail_after_pieces`` pieces
        it fails like a model that stops in the middle of an answer."""
        words = self.generate(prompt, max_tokens=max_tokens, timeout=timeout).split(" ")
        for i, word in enumerate(words):
            if self.fail_after_pieces is not None and i >= self.fail_after_pieces:
                raise AnswerModelFailed("The answer model cannot be reached (ReadError).")
            yield word if i == 0 else " " + word
