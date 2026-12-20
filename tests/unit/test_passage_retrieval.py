"""Page-bound context, reranking and local citation review through the answer use case."""

from collections.abc import Sequence
from dataclasses import replace

import pytest

from intellidoc_platform.adapters.outbound.memory.extraction import RecordingExtractionModel
from intellidoc_platform.application.answers import AnswerFinished, QuestionAnswering
from intellidoc_platform.application.ports import RerankingFailed
from intellidoc_platform.application.search import DocumentSearch
from intellidoc_platform.domain.providers import ModelProvider
from intellidoc_platform.domain.search import SearchFilter
from intellidoc_platform.domain.users import Principal
from tests.unit.conftest import Api


class PreferPrice:
    def __init__(self, fail: bool) -> None:
        self.fail = fail
        self.calls = 0

    def scores(self, question: str, texts: Sequence[str]) -> list[float]:
        self.calls += 1
        if self.fail:
            raise RerankingFailed
        return [float("Preisliste" in t) for t in texts]


def _service(
    api: Api, ranker: PreferPrice, reviewer: RecordingExtractionModel
) -> QuestionAnswering:
    return QuestionAnswering(
        DocumentSearch(api.store.unit_of_work, api.search_index, api.embedder),
        api.system_settings,
        {ModelProvider.LOCAL: api.answer_model},
        reranker=ranker,
        reviewer=reviewer,
    )


@pytest.mark.parametrize("fail", [False, True])
def test_local_review_and_reranker_fallback(api: Api, fail: bool) -> None:
    ranker = PreferPrice(fail)
    reviewer = RecordingExtractionModel(lambda _: {"1": {"supported": True, "quote": "Preisliste"}})
    reviewer.available = not fail
    service = _service(api, ranker, reviewer)
    user = Principal.from_user(api.users["carol"])
    event = list(service.stream(user, "2024-117"))[-1]
    assert isinstance(event, AnswerFinished)
    sources = event.result.sources
    assert ranker.calls == 1
    assert {s.page for s in sources} == {1, 3}
    assert len(reviewer.calls) == 1
    if fail:
        assert sources[0].supported is None
    else:
        assert sources[0].page == 3
        assert sources[0].quote == "Preisliste"
        assert sources[0].supported is True


def test_neighbors_are_separate_sources_and_never_expand_a_selection(api: Api) -> None:
    doc = api.documents["D1"].id
    chunks = [
        replace(
            c,
            headings=("Contract" if c.seq < 2 else "Appendix",),
            embedding_version=2,
            boxes=((0.1, 0.2, 0.9, 0.4),),
        )
        for c in api.store.chunks[doc]
    ]
    with api.store.unit_of_work() as uow:
        uow.chunks.replace(doc, chunks)
        uow.commit()
    user = Principal.from_user(api.users["carol"])
    service = _service(api, PreferPrice(False), RecordingExtractionModel())
    result = service.answer(user, "Kündigungsfrist")
    assert [s.page for s in result.sources] == [2, 1]
    assert result.sources[0].boxes == chunks[1].boxes
    assert result.sources[0].passage_id == chunks[1].id
    selected = SearchFilter(chunk_ids=frozenset({chunks[1].id}), chosen=True)
    only = service.answer(user, "Kündigungsfrist", filters=selected)
    assert [s.page for s in only.sources] == [2]
