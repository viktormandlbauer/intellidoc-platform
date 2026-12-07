"""In-memory adapters of the processing pipeline for unit and contract tests."""

import threading

from intellidoc_platform.application.ports import PublishFailed
from intellidoc_platform.domain.documents import ProcessingJob, TextSearchConfig


class InMemoryJobPublisher:
    """Collects published jobs; ``available = False`` simulates an unreachable broker."""

    def __init__(self) -> None:
        self.published: list[ProcessingJob] = []
        self.available = True
        self.fail_after: int | None = None
        """If set, only this many further publishes succeed."""
        self._lock = threading.Lock()

    def publish(self, job: ProcessingJob) -> None:
        with self._lock:
            if self.fail_after is not None:
                if self.fail_after <= 0:
                    raise PublishFailed("simulated broker failure")
                self.fail_after -= 1
            if not self.available:
                raise PublishFailed("The broker cannot be reached.")
            self.published.append(job)

    def take(self) -> ProcessingJob | None:
        """The oldest published job not yet taken, as a consumer would receive it."""
        with self._lock:
            return self.published.pop(0) if self.published else None

    def close(self) -> None:
        pass


class FixedLanguageDetector:
    def __init__(self, config: TextSearchConfig = TextSearchConfig.SIMPLE) -> None:
        self.config = config

    def detect(self, text: str) -> TextSearchConfig:
        return self.config
