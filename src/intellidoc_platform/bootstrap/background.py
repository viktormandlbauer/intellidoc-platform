"""Background loops of the API and the worker: a function run repeatedly in a daemon thread."""

import logging
import threading
from collections.abc import Callable

logger = logging.getLogger(__name__)


class PeriodicTask:
    """Runs ``function`` every ``interval`` seconds until stopped; errors are logged."""

    def __init__(self, name: str, function: Callable[[], object], interval: float) -> None:
        self._name = name
        self._function = function
        self._interval = interval
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name=name, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self, timeout: float = 10) -> None:
        self._stop.set()
        self._thread.join(timeout)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self._function()
            except Exception:
                logger.exception("%s failed; retrying in %s s", self._name, self._interval)
            self._stop.wait(self._interval)
