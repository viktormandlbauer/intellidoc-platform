"""``AnswerModel`` over the OpenAI-compatible chat completions API (ADR-0010).

The same client serves the local answer model (llama.cpp server, ADR-0015) and, later, an
external provider (US-16): only base URL, model and API key differ. An answer request carries
the prompt's two messages and nothing else: no tools, no functions, no response format. An
answer can also be streamed as server-sent events (ADR-0020).

As ``ExtractionModel`` (ADR-0019) the same client, configured only with the local model, adds a
``json_schema`` response format, which llama.cpp turns into a grammar, so the answer always
parses. Error messages never contain the prompt, the answer or the API key (CONTRIBUTING.md).
"""

import json
import time
from collections.abc import Iterator
from typing import Any

import httpx2
from pydantic import SecretStr

from intellidoc_platform.application.ports import AnswerModelFailed, ExtractionModelFailed
from intellidoc_platform.domain.answers import Prompt

TEMPERATURE = 0.1
"""Low, so answers stay close to the passages and repeated questions get similar answers."""


class OpenAiChatModel:
    def __init__(
        self,
        base_url: str,
        *,
        model: str,
        api_key: SecretStr | None = None,
        transport: httpx2.BaseTransport | None = None,
    ) -> None:
        """``base_url`` includes the API version, e.g. ``http://answer-model:8080/v1``."""
        headers = {}
        if api_key is not None:
            headers["Authorization"] = f"Bearer {api_key.get_secret_value()}"
        self._model = model
        self._client = httpx2.Client(
            base_url=base_url.rstrip("/"), headers=headers, transport=transport
        )

    def generate(self, prompt: Prompt, *, max_tokens: int, timeout: float) -> str:
        body = self._answer_body(prompt, max_tokens, stream=False)
        try:
            response = self._client.post("/chat/completions", json=body, timeout=timeout)
        except httpx2.TimeoutException:
            raise AnswerModelFailed("timeout") from None
        except httpx2.HTTPError as error:
            raise AnswerModelFailed(
                f"The answer model cannot be reached ({type(error).__name__})."
            ) from None
        if response.status_code != 200:
            raise AnswerModelFailed(f"The answer model responded {response.status_code}.")
        return _content(response)

    def stream(self, prompt: Prompt, *, max_tokens: int, timeout: float) -> Iterator[str]:
        """Server-sent events of the chat completions API: one ``data:`` line per piece, then
        ``data: [DONE]``. ``timeout`` bounds the whole answer, not each read."""
        body = self._answer_body(prompt, max_tokens, stream=True)
        deadline = time.monotonic() + timeout
        received = False
        try:
            with self._client.stream(
                "POST", "/chat/completions", json=body, timeout=timeout
            ) as response:
                if response.status_code != 200:
                    raise AnswerModelFailed(f"The answer model responded {response.status_code}.")
                for line in response.iter_lines():
                    if time.monotonic() > deadline:
                        raise AnswerModelFailed("timeout")
                    if not line.startswith("data:"):
                        continue
                    data = line[len("data:") :].strip()
                    if data == "[DONE]":
                        break
                    piece = _delta(data)
                    if piece:
                        received = True
                        yield piece
        except httpx2.TimeoutException:
            raise AnswerModelFailed("timeout") from None
        except httpx2.HTTPError as error:
            raise AnswerModelFailed(
                f"The answer model cannot be reached ({type(error).__name__})."
            ) from None
        if not received:
            raise AnswerModelFailed("The answer model sent no answer text.")

    def _answer_body(self, prompt: Prompt, max_tokens: int, *, stream: bool) -> dict[str, Any]:
        return {
            "model": self._model,
            "messages": [
                {"role": "system", "content": prompt.system},
                {"role": "user", "content": prompt.user},
            ],
            "max_tokens": max_tokens,
            "temperature": TEMPERATURE,
            "stream": stream,
        }

    def extract(
        self, prompt: Prompt, schema: dict[str, object], *, max_tokens: int, timeout: float
    ) -> str:
        body = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": prompt.system},
                {"role": "user", "content": prompt.user},
            ],
            "max_tokens": max_tokens,
            "temperature": 0,
            "stream": False,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "fields", "strict": True, "schema": schema},
            },
        }
        try:
            response = self._client.post("/chat/completions", json=body, timeout=timeout)
        except httpx2.TimeoutException:
            raise ExtractionModelFailed("timeout") from None
        except httpx2.HTTPError as error:
            raise ExtractionModelFailed(
                f"the extraction model cannot be reached ({type(error).__name__})"
            ) from None
        if response.status_code != 200:
            raise ExtractionModelFailed(f"the extraction model responded {response.status_code}")
        try:
            return _content(response)
        except AnswerModelFailed:
            raise ExtractionModelFailed("the extraction model sent no usable answer") from None

    def close(self) -> None:
        self._client.close()


def _delta(data: str) -> str:
    """The text of one streamed piece; empty for a piece without text (role, finish reason)."""
    try:
        body: Any = json.loads(data)
        choices = body["choices"]
        if not choices:
            return ""
        content = choices[0].get("delta", {}).get("content")
    except (ValueError, TypeError, KeyError, AttributeError):
        raise AnswerModelFailed("The answer model sent an invalid response.") from None
    return content if isinstance(content, str) else ""


def _content(response: httpx2.Response) -> str:
    try:
        body: Any = response.json()
        content = body["choices"][0]["message"]["content"]
    except (ValueError, TypeError, KeyError, IndexError):
        raise AnswerModelFailed("The answer model sent an invalid response.") from None
    if not isinstance(content, str) or not content.strip():
        raise AnswerModelFailed("The answer model sent no answer text.")
    return content.strip()
