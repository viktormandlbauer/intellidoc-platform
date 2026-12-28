"""The worker's RabbitMQ consumer (ADR-0007, diagrams/sequence.md §5-§6).

Consumes ``document.process`` with prefetch 1 and the dead-letter queue. Each message is handled
in a separate thread while this thread keeps the connection alive (heartbeats); the handler's
result is acknowledged through ``add_callback_threadsafe``:

- the handler returned: ack (processed, failed, dropped or abandoned all count as handled);
- the handler raised (e.g. the database is unreachable): nack with requeue after a pause, so the
  job is retried until the database is back. RabbitMQ does not count such a requeue towards the
  delivery limit; only returns after a consumer failure (a crashed worker) count, and those
  dead-letter a job that can never be claimed (ADR-0007).

A malformed message is rejected without requeue (job queue: dead-lettered; dead-letter queue:
dropped).
"""

import functools
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass

from pika.adapters.blocking_connection import BlockingChannel, BlockingConnection
from pika.exceptions import AMQPError
from pika.spec import Basic, BasicProperties

from intellidoc_platform.domain.documents import ProcessingJob

logger = logging.getLogger(__name__)

DEFAULT_RETRY_SECONDS = 5.0


@dataclass(frozen=True)
class Handlers:
    process: Callable[[ProcessingJob], object]
    """Processes a job of ``document.process``."""
    fail_undelivered: Callable[[ProcessingJob], object]
    """Handles a dead-lettered job."""


class JobConsumer:
    def __init__(
        self,
        connect: Callable[[], BlockingConnection],
        *,
        queue: str,
        dead_letter_queue: str,
        decode: Callable[[bytes], ProcessingJob],
        handlers: Handlers,
        stop: threading.Event,
        retry_seconds: float = DEFAULT_RETRY_SECONDS,
    ) -> None:
        self._connect = connect
        self._queue = queue
        self._dead_letter_queue = dead_letter_queue
        self._decode = decode
        self._handlers = handlers
        self._stop = stop
        self._retry = retry_seconds
        self._in_flight: list[threading.Thread] = []

    def run(self) -> None:
        """Consume until ``stop`` is set; reconnect after connection failures."""
        while not self._stop.is_set():
            try:
                self._consume()
            except (AMQPError, OSError) as error:
                logger.warning("RabbitMQ connection failed: %s; retrying", type(error).__name__)
                self._stop.wait(self._retry)

    def _consume(self) -> None:
        # Handlers of the previous connection finish first: their acks are lost, the broker
        # redelivers their messages, and the claim drops them.
        for thread in self._in_flight:
            thread.join()
        self._in_flight.clear()
        connection = self._connect()
        try:
            for queue, handler in (
                (self._queue, self._handlers.process),
                (self._dead_letter_queue, self._handlers.fail_undelivered),
            ):
                channel = connection.channel()
                channel.basic_qos(prefetch_count=1)
                channel.basic_consume(
                    queue,
                    on_message_callback=functools.partial(self._on_message, connection, handler),
                )
            logger.info("Consuming %s and %s", self._queue, self._dead_letter_queue)
            while not self._stop.is_set():
                connection.process_data_events(time_limit=1)
        finally:
            if connection.is_open:
                try:
                    connection.close()
                except (AMQPError, OSError):
                    logger.debug("Closing the RabbitMQ connection failed")

    def _on_message(
        self,
        connection: BlockingConnection,
        handler: Callable[[ProcessingJob], object],
        channel: BlockingChannel,
        method: Basic.Deliver,
        properties: BasicProperties,
        body: bytes,
    ) -> None:
        tag = method.delivery_tag
        if tag is None:  # never for a delivered message; pika types it as optional
            return
        try:
            job = self._decode(body)
        except ValueError:
            logger.error("Rejected a malformed message from %s", method.routing_key)
            channel.basic_reject(tag, requeue=False)
            return
        # Daemon thread: a stopping worker does not wait for a long parse; the document is
        # recovered by the sweep (ADR-0007).
        thread = threading.Thread(
            target=self._handle,
            args=(connection, channel, tag, handler, job),
            name=f"job-{job.document_id}",
            daemon=True,
        )
        self._in_flight = [t for t in self._in_flight if t.is_alive()]
        self._in_flight.append(thread)
        thread.start()

    def _handle(
        self,
        connection: BlockingConnection,
        channel: BlockingChannel,
        tag: int,
        handler: Callable[[ProcessingJob], object],
        job: ProcessingJob,
    ) -> None:
        try:
            handler(job)
        except Exception:
            logger.exception("Handling the job for document %s failed; requeued", job.document_id)
            self._stop.wait(self._retry)
            settle = functools.partial(channel.basic_nack, tag, requeue=True)
        else:
            settle = functools.partial(channel.basic_ack, tag)
        try:
            connection.add_callback_threadsafe(settle)
        except (AMQPError, OSError, ValueError):
            logger.warning("Could not acknowledge the job for document %s", job.document_id)
