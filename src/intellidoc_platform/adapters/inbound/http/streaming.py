"""Answers as server-sent events (ADR-0020).

A stream is one ``text/event-stream`` response with these events, each with one JSON ``data``
line:

* ``start``: generation has begun; the sources sent to the model (none cited yet), ``semantic``
  and ``search_question``;
* ``delta``: ``{"text": ...}``, the next piece of the answer as the model writes it, before
  markers to unknown passages are removed;
* ``done``: the final ``AnswerResponse``, the same body ``/answers`` returns; it replaces the
  pieces;
* ``error``: an ``ErrorResponse``, if generation fails after ``start``; the stream ends.

Everything that fails before generation starts (validation, scope, rewrite, retrieval, provider,
concurrency limit) still gets the usual error status, because the first event is produced before
the response is sent. A stream without an answer has only ``done``.
"""

import json
import logging
from collections.abc import Iterator
from typing import Any

from fastapi.responses import StreamingResponse

from intellidoc_platform.adapters.inbound.http.schemas import (
    AnswerResponse,
    AnswerSourceResponse,
)
from intellidoc_platform.application.answers import (
    AnswerDelta,
    AnswerEvent,
    AnswerFinished,
    AnswerStarted,
)
from intellidoc_platform.domain.errors import DomainError

logger = logging.getLogger(__name__)

MEDIA_TYPE = "text/event-stream"

STREAM_RESPONSE: dict[int | str, dict[str, Any]] = {
    200: {
        "description": (
            "Server-sent events `start`, `delta` (repeated), `done` or `error`; see the "
            "operation's description"
        ),
        "content": {MEDIA_TYPE: {"schema": {"type": "string"}}},
    }
}


def event_stream(events: Iterator[AnswerEvent]) -> StreamingResponse:
    """The response for ``events``; its first event is taken now, so errors before generation
    are raised here and mapped to their status as for any request."""
    first = next(events)
    return StreamingResponse(
        _encoded(first, events),
        media_type=MEDIA_TYPE,
        # No caching and no proxy buffering, so every piece reaches the client at once.
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _encoded(first: AnswerEvent, events: Iterator[AnswerEvent]) -> Iterator[str]:
    try:
        yield _event(first)
        for event in events:
            yield _event(event)
    except DomainError as error:
        # The status line is sent already; the error becomes the stream's last event.
        logger.warning("Answer stream ended with %s", error.code)
        yield _sse("error", {"code": error.code, "message": error.message})
    finally:
        # Also when the client goes away: the model request ends and the slot is released.
        close = getattr(events, "close", None)
        if close is not None:
            close()


def _event(event: AnswerEvent) -> str:
    match event:
        case AnswerStarted():
            return _sse(
                "start",
                {
                    "sources": [
                        AnswerSourceResponse.from_source(s).model_dump(mode="json")
                        for s in event.sources
                    ],
                    "semantic": event.semantic,
                    "search_question": event.search_question,
                },
            )
        case AnswerDelta():
            return _sse("delta", {"text": event.text})
        case AnswerFinished():
            return _sse("done", AnswerResponse.from_result(event.result).model_dump(mode="json"))


def _sse(name: str, data: object) -> str:
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
