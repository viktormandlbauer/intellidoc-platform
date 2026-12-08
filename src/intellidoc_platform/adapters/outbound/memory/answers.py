"""In-memory adapters of the answer path for unit and contract tests (ADR-0010)."""

import threading
from collections.abc import Callable, Iterator

from intellidoc_platform.application.ports import AnswerModelFailed
from intellidoc_platform.domain.answers import ANSWER_PROVIDER_SETTING, AnswerProvider, Prompt


class InMemorySystemSettings:
    """The settings after the migration: ``answer_provider`` is ``local``.

    ``available = False`` simulates a store that cannot be read.
    """

    def __init__(self) -> None:
        self.values: dict[str, str] = {ANSWER_PROVIDER_SETTING: AnswerProvider.LOCAL.value}
        self.available = True
        self.reads = 0

    def get(self, name: str) -> str | None:
        self.reads += 1
        if not self.available:
            raise ConnectionError("simulated database failure")
        return self.values.get(name)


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
