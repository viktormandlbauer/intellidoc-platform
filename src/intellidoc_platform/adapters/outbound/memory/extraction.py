"""In-memory ``ExtractionModel`` for unit tests (ADR-0019)."""

import json
from collections.abc import Callable

from intellidoc_platform.application.ports import ExtractionModelFailed
from intellidoc_platform.domain.answers import Prompt


class RecordingExtractionModel:
    """Records every prompt and schema and answers with ``reply``.

    ``reply`` returns the answer as a JSON-serializable object or a string sent as is;
    ``available = False`` simulates an unreachable model.
    """

    def __init__(self, reply: Callable[[Prompt], object] | None = None) -> None:
        self.reply: Callable[[Prompt], object] = reply or (lambda prompt: {})
        self.prompts: list[Prompt] = []
        self.schemas: list[dict[str, object]] = []
        self.calls: list[tuple[int, float]] = []
        self.available = True

    def extract(
        self, prompt: Prompt, schema: dict[str, object], *, max_tokens: int, timeout: float
    ) -> str:
        self.prompts.append(prompt)
        self.schemas.append(schema)
        self.calls.append((max_tokens, timeout))
        if not self.available:
            raise ExtractionModelFailed("the extraction model cannot be reached (ConnectError)")
        answer = self.reply(prompt)
        return answer if isinstance(answer, str) else json.dumps(answer)
