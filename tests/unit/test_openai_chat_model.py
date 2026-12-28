"""The OpenAI-compatible chat completions adapter against a stubbed transport (ADR-0010)."""

import json
import logging
from uuid import uuid4

import httpx2
import pytest
from pydantic import SecretStr

from intellidoc_platform.adapters.outbound.answer.openai_chat import TEMPERATURE, OpenAiChatModel
from intellidoc_platform.application.ports import AnswerModelFailed, ExtractionModelFailed
from intellidoc_platform.domain.answers import Prompt, PromptLimits, build_prompt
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


# --- Field extraction (ADR-0019) --------------------------------------------------------------

EXTRACTION_PROMPT = Prompt(system="Extract.", user="Fields: ... Document: RE-1", passages=())
SCHEMA: dict[str, object] = {"type": "object", "properties": {}, "required": []}


def test_extraction_asks_for_json_matching_the_schema_at_temperature_zero() -> None:
    requests: list[httpx2.Request] = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return httpx2.Response(200, json=_completion(' {"number": null} '))

    content = _model(httpx2.MockTransport(handle)).extract(
        EXTRACTION_PROMPT, SCHEMA, max_tokens=512, timeout=300
    )

    assert content == '{"number": null}'
    (request,) = requests
    assert request.extensions["timeout"]["read"] == 300
    assert json.loads(request.content) == {
        "model": "local-model",
        "messages": [
            {"role": "system", "content": "Extract."},
            {"role": "user", "content": "Fields: ... Document: RE-1"},
        ],
        "max_tokens": 512,
        "temperature": 0,
        "stream": False,
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "fields", "strict": True, "schema": SCHEMA},
        },
    }


@pytest.mark.parametrize(
    ("outcome", "message"),
    [
        (httpx2.Response(500), "responded 500"),
        (httpx2.Response(200, json=_completion(None)), "no usable answer"),
        (httpx2.ReadTimeout("timed out"), "timeout"),
        (httpx2.ConnectError("refused"), "cannot be reached"),
    ],
)
def test_extraction_failures_raise_extraction_model_failed(
    outcome: httpx2.Response | Exception, message: str
) -> None:
    def handle(request: httpx2.Request) -> httpx2.Response:
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    with pytest.raises(ExtractionModelFailed, match=message):
        _model(httpx2.MockTransport(handle)).extract(
            EXTRACTION_PROMPT, SCHEMA, max_tokens=10, timeout=30
        )


# --- Streaming (ADR-0020) ---------------------------------------------------------------------


def _sse(*pieces: object, done: bool = True) -> str:
    events = [
        "data: " + json.dumps({"choices": [{"index": 0, "delta": {"role": "assistant"}}]}) + "\n\n"
    ]
    for piece in pieces:
        events.append(
            "data: " + json.dumps({"choices": [{"index": 0, "delta": {"content": piece}}]}) + "\n\n"
        )
    events.append(
        "data: " + json.dumps({"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
    )
    events.append("\n\n")
    if done:
        events.append("data: [DONE]\n\n")
    return "".join(events)


def test_a_streamed_answer_arrives_in_pieces() -> None:
    requests: list[httpx2.Request] = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return httpx2.Response(
            200,
            text=": keep-alive\n\n" + _sse("Drei", " Monate", " [1].", None),
            headers={"content-type": "text/event-stream"},
        )

    pieces = list(_model(httpx2.MockTransport(handle)).stream(PROMPT, max_tokens=50, timeout=30))

    assert pieces == ["Drei", " Monate", " [1]."]
    body = json.loads(requests[0].content)
    assert body["stream"] is True
    assert body["max_tokens"] == 50
    assert not {"tools", "functions", "tool_choice"} & set(body)


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (httpx2.Response(503, json={"error": {"message": "Loading model"}}), "responded 503"),
        (httpx2.Response(200, text=_sse()), "no answer text"),
        (httpx2.Response(200, text="data: not json\n\n"), "invalid response"),
    ],
)
def test_stream_failures_raise_answer_model_failed_without_content(
    response: httpx2.Response, message: str
) -> None:
    model = _model(httpx2.MockTransport(lambda _: response), api_key=SecretStr(API_KEY))

    with pytest.raises(AnswerModelFailed, match=message) as error:
        list(model.stream(PROMPT, max_tokens=10, timeout=30))

    assert PASSAGE_TEXT not in str(error.value)
    assert API_KEY not in str(error.value)


@pytest.mark.parametrize(
    ("raised", "message"),
    [
        (httpx2.ReadTimeout("timed out"), "timeout"),
        (httpx2.ConnectError("refused"), "cannot be reached"),
    ],
)
def test_stream_transport_errors_raise_answer_model_failed(raised: Exception, message: str) -> None:
    def handle(request: httpx2.Request) -> httpx2.Response:
        raise raised

    with pytest.raises(AnswerModelFailed, match=message):
        list(_model(httpx2.MockTransport(handle)).stream(PROMPT, max_tokens=10, timeout=30))


def test_a_stream_past_its_deadline_raises_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = iter([0.0, 1.0, 100.0, 200.0])
    monkeypatch.setattr(
        "intellidoc_platform.adapters.outbound.answer.openai_chat.time.monotonic",
        lambda: next(clock),
    )
    response = httpx2.Response(200, text=_sse("Drei", " Monate"))
    model = _model(httpx2.MockTransport(lambda _: response))

    with pytest.raises(AnswerModelFailed, match="timeout"):
        list(model.stream(PROMPT, max_tokens=10, timeout=30))
