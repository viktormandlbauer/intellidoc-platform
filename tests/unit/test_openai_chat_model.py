"""The OpenAI-compatible chat completions adapter against a stubbed transport (ADR-0010)."""

import json
import logging
from uuid import uuid4

import httpx2
import pytest
from pydantic import SecretStr

from intellidoc_platform.adapters.outbound.answer.openai_chat import TEMPERATURE, OpenAiChatModel
from intellidoc_platform.application.ports import AnswerModelFailed
from intellidoc_platform.domain.answers import PromptLimits, build_prompt
from intellidoc_platform.domain.search import Passage

API_KEY = "sk-test-secret-key-0123456789"
PASSAGE_TEXT = "Die Kündigungsfrist beträgt drei Monate."
PROMPT = build_prompt(
    "Wie lang ist die Frist?",
    [
        Passage(
            chunk_id=uuid4(),
            document_id=uuid4(),
            document_name="Rahmenvertrag.pdf",
            repository_id=uuid4(),
            repository_name="Legal",
            page=2,
            text=PASSAGE_TEXT,
            score=0.03,
            exact_match=False,
            similarity=0.8,
        )
    ],
    PromptLimits(),
)


def _completion(content: object) -> dict[str, object]:
    return {
        "id": "chatcmpl-1",
        "object": "chat.completion",
        "choices": [
            {
                "index": 0,
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": content},
            }
        ],
    }


def _model(handler: httpx2.MockTransport, api_key: SecretStr | None = None) -> OpenAiChatModel:
    return OpenAiChatModel(
        "http://answer-model:8080/v1/", model="local-model", api_key=api_key, transport=handler
    )


def test_the_request_carries_the_two_messages_and_the_bounds_only() -> None:
    requests: list[httpx2.Request] = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return httpx2.Response(200, json=_completion("  Drei Monate [1].  "))

    answer = _model(httpx2.MockTransport(handle)).generate(PROMPT, max_tokens=123, timeout=30)

    assert answer == "Drei Monate [1]."
    (request,) = requests
    assert request.url.path == "/v1/chat/completions"
    assert "authorization" not in request.headers
    body = json.loads(request.content)
    assert body == {
        "model": "local-model",
        "messages": [
            {"role": "system", "content": PROMPT.system},
            {"role": "user", "content": PROMPT.user},
        ],
        "max_tokens": 123,
        "temperature": TEMPERATURE,
        "stream": False,
    }
    # No tools: the model has no access to anything but the prompt (ADR-0010).
    assert not {"tools", "functions", "tool_choice"} & set(body)


def test_an_api_key_is_sent_as_bearer_token() -> None:
    def handle(request: httpx2.Request) -> httpx2.Response:
        assert request.headers["authorization"] == f"Bearer {API_KEY}"
        return httpx2.Response(200, json=_completion("Drei Monate [1]."))

    model = _model(httpx2.MockTransport(handle), api_key=SecretStr(API_KEY))

    assert model.generate(PROMPT, max_tokens=10, timeout=30) == "Drei Monate [1]."


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (httpx2.Response(503, json={"error": {"message": "Loading model"}}), "responded 503"),
        (httpx2.Response(401, json={"error": {"message": "bad key"}}), "responded 401"),
        (httpx2.Response(200, text="not json"), "invalid response"),
        (httpx2.Response(200, json={"choices": []}), "invalid response"),
        (httpx2.Response(200, json=_completion(None)), "no answer text"),
        (httpx2.Response(200, json=_completion("   ")), "no answer text"),
    ],
)
def test_failures_raise_answer_model_failed_without_content(
    response: httpx2.Response, message: str, caplog: pytest.LogCaptureFixture
) -> None:
    model = _model(httpx2.MockTransport(lambda _: response), api_key=SecretStr(API_KEY))

    with caplog.at_level(logging.DEBUG), pytest.raises(AnswerModelFailed, match=message) as error:
        model.generate(PROMPT, max_tokens=10, timeout=30)

    # Neither the prompt nor the API key appears in the error or the logs (NFR-4).
    for text in (str(error.value), caplog.text):
        assert PASSAGE_TEXT not in text
        assert API_KEY not in text


@pytest.mark.parametrize(
    ("raised", "message"),
    [
        (httpx2.ReadTimeout("timed out"), "timeout"),
        (httpx2.ConnectError("refused"), "cannot be reached"),
    ],
)
def test_transport_errors_raise_answer_model_failed(raised: Exception, message: str) -> None:
    def handle(request: httpx2.Request) -> httpx2.Response:
        raise raised

    with pytest.raises(AnswerModelFailed, match=message):
        _model(httpx2.MockTransport(handle)).generate(PROMPT, max_tokens=10, timeout=30)


def test_the_timeout_is_passed_to_the_request() -> None:
    def handle(request: httpx2.Request) -> httpx2.Response:
        assert request.extensions["timeout"]["read"] == 42
        return httpx2.Response(200, json=_completion("Drei Monate [1]."))

    _model(httpx2.MockTransport(handle)).generate(PROMPT, max_tokens=10, timeout=42)
