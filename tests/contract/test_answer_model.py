"""Contract of the AnswerModel port (ADR-0010): the recording model and an OpenAI-compatible
answer model service.

The service variant runs against the llama.cpp server of docker/answer-model.Dockerfile; in CI
with a small model (code.yml), so it checks the protocol, not answer quality. Answer quality and
source correctness are evaluated with the NFR-3 evaluation set (ADR-0015). A provider counts as
supported only if it passes this suite (ADR-0010).
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from uuid import uuid4

import pytest
from pydantic import SecretStr

from intellidoc_platform.adapters.outbound.answer.openai_chat import OpenAiChatModel
from intellidoc_platform.adapters.outbound.memory.answers import RecordingAnswerModel
from intellidoc_platform.application.ports import AnswerModel, AnswerModelFailed
from intellidoc_platform.domain.answers import PromptLimits, build_prompt
from intellidoc_platform.domain.search import Passage

TIMEOUT = 120.0
# A closed port on the loopback interface: connecting fails at once.
UNREACHABLE_URL = "http://127.0.0.1:9/v1"
PROMPT = build_prompt(
    "Wie lang ist die Kündigungsfrist?",
    [
        Passage(
            chunk_id=uuid4(),
            document_id=uuid4(),
            document_name="Rahmenvertrag.pdf",
            repository_id=uuid4(),
            repository_name="Legal",
            page=2,
            text="Die Kündigungsfrist beträgt drei Monate zum Ende eines Kalenderquartals.",
            score=0.03,
            exact_match=False,
            similarity=0.8,
        )
    ],
    PromptLimits(),
)


@dataclass
class Subject:
    model: AnswerModel
    make_unreachable: Callable[[], AnswerModel]


@pytest.fixture(
    params=["memory", pytest.param("service", marks=pytest.mark.answer_model_service)],
)
def subject(request: pytest.FixtureRequest) -> Iterator[Subject]:
    if request.param == "memory":

        def unreachable_memory() -> AnswerModel:
            model = RecordingAnswerModel()
            model.available = False
            return model

        yield Subject(RecordingAnswerModel(), unreachable_memory)
        return
    url: str = request.getfixturevalue("answer_model_url")
    name: str = request.getfixturevalue("answer_model_name")
    api_key: SecretStr | None = request.getfixturevalue("answer_model_api_key")
    clients: list[OpenAiChatModel] = []

    def make(base_url: str) -> OpenAiChatModel:
        # llama.cpp serves one model under its alias and ignores the name; an external
        # provider needs its model name and API key.
        client = OpenAiChatModel(base_url, model=name, api_key=api_key)
        clients.append(client)
        return client

    yield Subject(make(url), lambda: make(UNREACHABLE_URL))
    for client in clients:
        client.close()


def test_an_answer_is_non_empty_text(subject: Subject) -> None:
    answer = subject.model.generate(PROMPT, max_tokens=64, timeout=TIMEOUT)

    assert isinstance(answer, str)
    assert answer.strip() == answer
    assert answer


def test_the_answer_is_at_most_max_tokens_long(subject: Subject) -> None:
    # A token is at most one word here (or a part of one), so words bound tokens from below.
    answer = subject.model.generate(PROMPT, max_tokens=5, timeout=TIMEOUT)

    assert 1 <= len(answer.split()) <= 5


def test_an_unreachable_model_raises(subject: Subject) -> None:
    with pytest.raises(AnswerModelFailed):
        subject.make_unreachable().generate(PROMPT, max_tokens=16, timeout=TIMEOUT)


def test_a_model_that_does_not_answer_in_time_raises(subject: Subject) -> None:
    with pytest.raises(AnswerModelFailed, match="timeout"):
        subject.model.generate(PROMPT, max_tokens=256, timeout=0.001)
