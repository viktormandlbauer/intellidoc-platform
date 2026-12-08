"""Use case of US-13: generated answers with page-level sources (ADR-0010).

Retrieve → keep relevant passages → select the provider → build the prompt → generate → attach
sources. Passages come only from the passage operation of search, with the Principal's
repository scope read in the same request (REQ-ANS-1, REQ-ANS-3); there is no second retrieval
path. Without a relevant passage the model is not called (REQ-ANS-4).
"""

import logging
import threading
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from uuid import UUID

from intellidoc_platform.application.ports import (
    AnswerModel,
    AnswerModelFailed,
    SystemSettings,
)
from intellidoc_platform.application.search import DocumentSearch
from intellidoc_platform.domain.answers import (
    ANSWER_PROVIDER_SETTING,
    AnswerProvider,
    Prompt,
    PromptLimits,
    Source,
    attach_sources,
    build_prompt,
    is_relevant,
    question_text,
)
from intellidoc_platform.domain.errors import ServiceUnavailable
from intellidoc_platform.domain.search import NO_FILTER, SearchFilter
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
    candidates: int = 20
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

    @property
    def answered(self) -> bool:
        return self.answer is not None


class QuestionAnswering:
    def __init__(
        self,
        search: DocumentSearch,
        settings: SystemSettings,
        models: Mapping[AnswerProvider, AnswerModel],
        limits: AnswerLimits | None = None,
    ) -> None:
        """``models`` holds the providers whose connection is configured; a provider that is
        missing cannot answer, and a request while the setting names it gets 503."""
        self._search = search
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
    ) -> AnswerResult:
        """An answer generated only from relevant passages the Principal may currently find.

        REQ-ANS-1..4, REQ-CTX-4. A requested repository without a role gives ``NotFound`` as in
        search; an empty scope or a filter that matches nothing gives "no answer available"
        without retrieval. ``filters`` narrows the passages like a search (ADR-0017); its
        minimum similarity can only raise the relevance threshold.
        """
        text = question_text(question)
        retrieved = self._search.passages(
            principal, text, repository_ids, filters=filters, limit=self._limits.candidates
        )
        threshold = filters.min_similarity_above(self._limits.min_similarity)
        relevant = [passage for passage in retrieved.passages if is_relevant(passage, threshold)]
        if not relevant:
            return AnswerResult(answer=None, sources=[], semantic=retrieved.semantic)
        model = self._select_model()
        prompt = build_prompt(text, relevant, self._limits.prompt)
        reply = self._generate(model, prompt)
        answer, sources = attach_sources(reply, prompt.passages)
        if not answer:
            logger.warning("The answer model sent an empty answer")
            raise AnswerModelUnavailable()
        return AnswerResult(answer=answer, sources=sources, semantic=retrieved.semantic)

    def _select_model(self) -> AnswerModel:
        """The model of the provider the setting names, read now, without a cache (ADR-0010).

        Fails closed: if the setting cannot be read or names a provider without a configured
        connection, no model is called and the other provider is not used instead.
        """
        try:
            value = self._settings.get(ANSWER_PROVIDER_SETTING)
        except Exception as error:
            # Only the error type: messages can contain connection details.
            logger.warning("Reading the answer provider setting failed: %s", type(error).__name__)
            raise AnswerProviderUnavailable() from None
        try:
            provider = AnswerProvider(value or "")
        except ValueError:
            logger.warning("The answer provider setting has an unknown value")
            raise AnswerProviderUnavailable() from None
        model = self._models.get(provider)
        if model is None:
            logger.warning("The answer provider %s has no configured connection", provider)
            raise AnswerProviderUnavailable()
        return model

    def _generate(self, model: AnswerModel, prompt: Prompt) -> str:
        if not self._slots.acquire(blocking=False):
            logger.warning("Answer rejected: the concurrency limit is reached")
            raise AnswerModelBusy()
        try:
            return model.generate(
                prompt,
                max_tokens=self._limits.max_output_tokens,
                timeout=self._limits.timeout_seconds,
            )
        except AnswerModelFailed as error:
            # The adapter's message describes the failure, never the prompt or the answer.
            logger.warning("Answer generation failed: %s", error)
            raise AnswerModelUnavailable() from None
        finally:
            self._slots.release()
