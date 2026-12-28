"""Use case of US-13: generated answers with page-level sources (ADR-0010, ADR-0020).

(Rewrite a follow-up question) → retrieve → keep relevant passages → select the provider → build
the prompt → generate, at once or streamed → attach sources. Passages come only from the passage
operation of search, with the Principal's repository scope read in the same request (REQ-ANS-1,
REQ-ANS-3); there is no second retrieval path. Without a relevant passage the answer model is not
called (REQ-ANS-4); a follow-up question is rewritten before retrieval, so that call happens
even then (REQ-ANS-6).
"""

import logging
import math
import threading
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from uuid import UUID

from intellidoc_platform.application.ports import (
    AnswerModel,
    AnswerModelFailed,
    ExtractionModel,
    ExtractionModelFailed,
    Reranker,
    RerankingFailed,
    SystemSettings,
)
from intellidoc_platform.application.providers import select_provider
from intellidoc_platform.application.search import DocumentSearch
from intellidoc_platform.domain.answers import (
    REWRITE_MAX_TOKENS,
    Prompt,
    PromptLimits,
    Source,
    Turn,
    attach_sources,
    build_prompt,
    build_rewrite_prompt,
    conversation,
    is_relevant,
    question_text,
    review_request,
    reviewed_sources,
    standalone_question,
)
from intellidoc_platform.domain.errors import ServiceUnavailable
from intellidoc_platform.domain.providers import ANSWER_PROVIDER_SETTING, ModelProvider
from intellidoc_platform.domain.search import NO_FILTER, Passage, SearchFilter
from intellidoc_platform.domain.users import Principal

logger = logging.getLogger(__name__)

DEFAULT_ANSWER_MIN_SIMILARITY = 0.55
DEFAULT_MAX_OUTPUT_TOKENS = 384
DEFAULT_ANSWER_TIMEOUT_SECONDS = 90.0
DEFAULT_ANSWER_CONCURRENCY = 2


class AnswerProviderUnavailable(ServiceUnavailable):
    """The answer-provider setting cannot be read or names a provider without a connection;
    no model was called (fail closed, ADR-0010)."""

    code = "answer_provider_unavailable"

    def __init__(self) -> None:
        super().__init__("Answers are not available: the answer provider cannot be determined.")


class AnswerModelBusy(ServiceUnavailable):
    """The concurrency limit of answer generation is reached (ADR-0010)."""

    code = "answer_model_busy"

    def __init__(self) -> None:
        super().__init__("Too many answers are being generated; try again later.")


class AnswerModelUnavailable(ServiceUnavailable):
    """The answer model failed or did not answer in time (ADR-0010)."""

    code = "answer_model_unavailable"

    def __init__(self) -> None:
        super().__init__("The answer model is not available or did not answer in time.")


@dataclass(frozen=True)
class AnswerLimits:
    """Relevance, prompt, time and load bounds of answers (ADR-0010).

    * ``min_similarity``: cosine similarity from which a passage without an exact-term match
      counts as relevant; at least the minimum similarity of search (checked in the
      configuration). Provisional until it is tuned with the NFR-3 evaluation set.
    * ``candidates``: passages retrieved before the relevance filter.
    * ``prompt``: number of passages and token budget of the prompt.
    * ``max_output_tokens``, ``timeout_seconds``: per model call.
    * ``concurrency``: answers generated at the same time by this API process; a request
      beyond it gets 503 at once instead of waiting.
    """

    min_similarity: float = DEFAULT_ANSWER_MIN_SIMILARITY
    candidates: int = 40
    prompt: PromptLimits = field(default_factory=PromptLimits)
    max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS
    timeout_seconds: float = DEFAULT_ANSWER_TIMEOUT_SECONDS
    concurrency: int = DEFAULT_ANSWER_CONCURRENCY

    def __post_init__(self) -> None:
        if not -1.0 <= self.min_similarity <= 1.0:
            raise ValueError("min_similarity must be between -1 and 1")
        if self.candidates < 1:
            raise ValueError("candidates must be at least 1")
        if self.max_output_tokens < 1:
            raise ValueError("max_output_tokens must be at least 1")
        if self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        if self.concurrency < 1:
            raise ValueError("concurrency must be at least 1")


@dataclass(frozen=True)
class AnswerResult:
    answer: str | None
    """The generated answer; ``None`` if no answer is available (REQ-ANS-4)."""
    sources: list[Source]
    """One source per passage sent to the model, numbered as the answer's ``[n]`` markers."""
    semantic: bool
    """Whether retrieval used the question's vector; ``False`` if it could not be embedded,
    then only passages with an exact-term match can be relevant."""
    search_question: str | None = None
    """The standalone question a follow-up question was rewritten to and answered as
    (REQ-ANS-6); ``None`` for a question without earlier turns."""

    @property
    def answered(self) -> bool:
        return self.answer is not None


@dataclass(frozen=True)
class AnswerStarted:
    """Generation has begun: the passages sent to the model, none cited yet (ADR-0020)."""

    sources: list[Source]
    semantic: bool
    search_question: str | None


@dataclass(frozen=True)
class AnswerDelta:
    """The next piece of the answer text as the model generates it, before unknown ``[n]``
    markers are removed."""

    text: str


@dataclass(frozen=True)
class AnswerFinished:
    """The final answer, as ``answer`` returns it; the last event of every stream."""

    result: AnswerResult


AnswerEvent = AnswerStarted | AnswerDelta | AnswerFinished


@dataclass(frozen=True)
class _Prepared:
    """Retrieval is done and passages are relevant: what generation needs."""

    model: AnswerModel
    prompt: Prompt
    semantic: bool
    search_question: str | None


class QuestionAnswering:
    def __init__(
        self,
        search: DocumentSearch,
        settings: SystemSettings,
        models: Mapping[ModelProvider, AnswerModel],
        limits: AnswerLimits | None = None,
        *,
        reranker: Reranker | None = None,
        reviewer: ExtractionModel | None = None,
    ) -> None:
        """``models`` holds the providers whose connection is configured; a provider that is
        missing cannot answer, and a request while the setting names it gets 503."""
        self._search = search
        self._reranker = reranker
        self._reviewer = reviewer
        self._settings = settings
        self._models = dict(models)
        self._limits = limits or AnswerLimits()
        self._slots = threading.BoundedSemaphore(self._limits.concurrency)

    def answer(
        self,
        principal: Principal,
        question: str,
        repository_ids: Collection[UUID] | None = None,
        *,
        filters: SearchFilter = NO_FILTER,
        history: Sequence[Turn] = (),
    ) -> AnswerResult:
        """An answer generated only from relevant passages the Principal may currently find.

        REQ-ANS-1..4, REQ-ANS-6, REQ-CTX-4. A requested repository without a role gives
        ``NotFound`` as in search; an empty scope or a filter that matches nothing gives "no
        answer available" without retrieval. ``filters`` narrows the passages like a search
        (ADR-0017); its minimum similarity can only raise the relevance threshold, and a chosen
        selection (a context) is used without it (ADR-0017, rule 10). With
        ``history``, the question is a follow-up: the model first rewrites it into a standalone
        question, which is searched and answered instead (ADR-0020).
        """
        prepared = self._prepare(principal, question, repository_ids, filters, history)
        if isinstance(prepared, AnswerResult):
            return prepared
        reply = self._generate(prepared.model, prepared.prompt, self._limits.max_output_tokens)
        return self._finish(reply, prepared)

    def stream(
        self,
        principal: Principal,
        question: str,
        repository_ids: Collection[UUID] | None = None,
        *,
        filters: SearchFilter = NO_FILTER,
        history: Sequence[Turn] = (),
    ) -> Iterator[AnswerEvent]:
        """The answer of ``answer`` as events (ADR-0020): ``AnswerStarted``, ``AnswerDelta``
        for every piece of text, then ``AnswerFinished``; or only ``AnswerFinished`` if no
        answer is available.

        Everything that can fail before generation (scope, rewrite, retrieval, provider,
        concurrency limit) raises on the first ``next``, so a caller can still answer with an
        error status. ``AnswerModelUnavailable`` can also come later, between pieces. The
        concurrency slot is held from the first event until the stream ends or is closed.
        """
        prepared = self._prepare(principal, question, repository_ids, filters, history)
        if isinstance(prepared, AnswerResult):
            yield AnswerFinished(prepared)
            return
        if not self._slots.acquire(blocking=False):
            logger.warning("Answer rejected: the concurrency limit is reached")
            raise AnswerModelBusy()
        parts: list[str] = []
        try:
            yield AnswerStarted(
                sources=attach_sources("", prepared.prompt.passages)[1],
                semantic=prepared.semantic,
                search_question=prepared.search_question,
            )
            pieces = prepared.model.stream(
                prepared.prompt,
                max_tokens=self._limits.max_output_tokens,
                timeout=self._limits.timeout_seconds,
            )
            try:
                for piece in pieces:
                    parts.append(piece)
                    yield AnswerDelta(piece)
            except AnswerModelFailed as error:
                logger.warning("Answer generation failed: %s", error)
                raise AnswerModelUnavailable() from None
        finally:
            self._slots.release()
        yield AnswerFinished(self._finish("".join(parts), prepared))

    def _prepare(
        self,
        principal: Principal,
        question: str,
        repository_ids: Collection[UUID] | None,
        filters: SearchFilter,
        history: Sequence[Turn],
    ) -> "AnswerResult | _Prepared":
        """Rewrite a follow-up, retrieve, keep relevant passages, select the model and build
        the prompt; "no answer available" if no passage is relevant."""
        text = question_text(question)
        turns = conversation(history)
        search_question = self._rewrite(text, turns) if turns else None
        query = search_question or text
        retrieved = self._search.passages(
            principal, query, repository_ids, filters=filters, limit=self._limits.candidates
        )
        if filters.chosen:
            # The user chose these passages (a context): they rank, but none is dropped.
            relevant = list(retrieved.passages)
        else:
            threshold = filters.min_similarity_above(self._limits.min_similarity)
            relevant = [p for p in retrieved.passages if is_relevant(p, threshold)]
        if not relevant:
            return AnswerResult(
                answer=None,
                sources=[],
                semantic=retrieved.semantic,
                search_question=search_question,
            )
        relevant = self._rank(query, relevant)
        # Fill spare prompt slots with context, never displacing a direct match.
        if len(relevant) < self._limits.prompt.max_passages and not filters.chosen:
            seeds = [p for p in relevant[:2] if p.headings and p.embedding_version >= 2]
            seen = {p.chunk_id for p in relevant}
            neighbors = self._search.neighbors(principal, seeds, filters)
            for seed in seeds:
                for p in neighbors:
                    if (
                        p.document_id == seed.document_id
                        and abs(seed.seq - p.seq) == 1
                        and p.chunk_id not in seen
                    ):
                        relevant.append(p)
                        seen.add(p.chunk_id)
        return _Prepared(
            model=self._select_model(),
            prompt=build_prompt(query, relevant, self._limits.prompt),
            semantic=retrieved.semantic,
            search_question=search_question,
        )

    def _rank(self, query: str, passages: list[Passage]) -> list[Passage]:
        if not self._reranker or len(passages) < 2:
            return passages
        try:
            texts = ["\n".join((*p.headings, p.text)) for p in passages]
            scores = self._reranker.scores(query, texts)
            if len(scores) != len(texts) or not all(math.isfinite(x) for x in scores):
                raise RerankingFailed
        except RerankingFailed:
            logger.warning("Reranking unavailable, keeping hybrid order")
            return passages
        pairs = zip(passages, scores, strict=True)
        return [p for p, _ in sorted(pairs, key=lambda pair: -pair[1])]

    def _rewrite(self, question: str, turns: Sequence[Turn]) -> str:
        """The follow-up question as a standalone question, by the selected provider, which
        gets the conversation as it gets passages (REQ-ANS-5, REQ-ANS-6)."""
        model = self._select_model()
        reply = self._generate(model, build_rewrite_prompt(turns, question), REWRITE_MAX_TOKENS)
        return standalone_question(reply, question)

    def _select_model(self) -> AnswerModel:
        """The model of the provider the setting names, read now, without a cache (ADR-0010).

        Fails closed: if the setting cannot be read or names a provider without a configured
        connection, no model is called and the other provider is not used instead.
        """
        provider = select_provider(self._settings, ANSWER_PROVIDER_SETTING)
        if provider is None:
            raise AnswerProviderUnavailable()
        model = self._models.get(provider)
        if model is None:
            logger.warning("The answer provider %s has no configured connection", provider)
            raise AnswerProviderUnavailable()
        return model

    def _generate(self, model: AnswerModel, prompt: Prompt, max_tokens: int) -> str:
        if not self._slots.acquire(blocking=False):
            logger.warning("Answer rejected: the concurrency limit is reached")
            raise AnswerModelBusy()
        try:
            return model.generate(
                prompt, max_tokens=max_tokens, timeout=self._limits.timeout_seconds
            )
        except AnswerModelFailed as error:
            # The adapter's message describes the failure, never the prompt or the answer.
            logger.warning("Answer generation failed: %s", error)
            raise AnswerModelUnavailable() from None
        finally:
            self._slots.release()

    def _finish(self, reply: str, prepared: _Prepared) -> AnswerResult:
        passages = prepared.prompt.passages
        answer, sources = attach_sources(reply, passages)
        if not answer:
            raise AnswerModelUnavailable()
        # Review is best effort. Never make an additional external provider call.
        if (
            self._reviewer
            and prepared.model is self._models.get(ModelProvider.LOCAL)
            and any(s.cited for s in sources)
            and self._slots.acquire(blocking=False)
        ):
            try:
                prompt, schema = review_request(answer, sources, passages)
                raw = self._reviewer.extract(
                    prompt, schema, max_tokens=512, timeout=min(20.0, self._limits.timeout_seconds)
                )
                sources = reviewed_sources(raw, sources, passages)
            except (ExtractionModelFailed, ValueError):
                logger.warning("Citation review unavailable")
            finally:
                self._slots.release()
        return AnswerResult(
            answer=answer,
            sources=sources,
            semantic=prepared.semantic,
            search_question=prepared.search_question,
        )
