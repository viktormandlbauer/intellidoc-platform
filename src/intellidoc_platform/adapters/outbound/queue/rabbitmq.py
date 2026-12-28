"""RabbitMQ: queue topology, message format and the ``JobPublisher`` (ADR-0007).

Topology, declared by every client before use (declaring is idempotent):

- ``document.process``: durable quorum queue for processing jobs. A message that is returned to
  the queue more often than the delivery limit because its consumer failed (its channel or
  connection closed without an ack, e.g. the worker crashed before the claim) is dead-lettered,
  at least once, to
- ``document.process.dlx``, a fanout exchange bound to
- ``document.process.dead``, the durable quorum queue of the dead-letter consumer.

Queue arguments cannot change once a queue exists: after changing the delivery limit, delete
``document.process`` (when it is empty) so that it is declared again.
"""

import json
import logging
from dataclasses import dataclass
from uuid import UUID

import pika
from pika.adapters.blocking_connection import BlockingChannel, BlockingConnection
from pika.exceptions import AMQPError

from intellidoc_platform.application.ports import PublishFailed
from intellidoc_platform.domain.documents import JobKind, ProcessingJob

logger = logging.getLogger(__name__)

DEFAULT_DELIVERY_LIMIT = 5
CONNECT_TIMEOUT_SECONDS = 5


@dataclass(frozen=True)
class QueueTopology:
    queue: str = "document.process"
    dead_letter_exchange: str = "document.process.dlx"
    dead_letter_queue: str = "document.process.dead"
    delivery_limit: int = DEFAULT_DELIVERY_LIMIT


def encode_job(job: ProcessingJob) -> bytes:
    return json.dumps(
        {
            "document_id": str(job.document_id),
            "enqueue_generation": job.enqueue_generation,
            "kind": job.kind.value,
        }
    ).encode()


def decode_job(body: bytes) -> ProcessingJob:
    """Raises ``ValueError`` for a malformed message."""
    try:
        data = json.loads(body)
        generation = data["enqueue_generation"]
        if not isinstance(generation, int) or isinstance(generation, bool) or generation < 1:
            raise ValueError("invalid enqueue generation")
        # Messages published before job kinds existed are processing jobs (ADR-0019).
        kind = JobKind(data.get("kind", JobKind.PROCESS.value))
        return ProcessingJob(UUID(data["document_id"]), generation, kind)
    except (KeyError, TypeError, AttributeError, ValueError) as error:
        raise ValueError("malformed processing job") from error


class RabbitMqBroker:
    """Opens connections to RabbitMQ and declares the topology."""

    def __init__(self, url: str, topology: QueueTopology | None = None) -> None:
        self._parameters = pika.URLParameters(url)
        self._parameters.connection_attempts = 1
        self._parameters.socket_timeout = CONNECT_TIMEOUT_SECONDS
        self._parameters.blocked_connection_timeout = 30
        self.topology = topology or QueueTopology()

    def connect(self) -> BlockingConnection:
        """A new connection; the topology is declared. Raises ``AMQPError`` or ``OSError``."""
        connection = pika.BlockingConnection(self._parameters)
        try:
            self.declare(connection.channel())
        except BaseException:
            connection.close()
            raise
        return connection

    def declare(self, channel: BlockingChannel) -> None:
        topology = self.topology
        channel.exchange_declare(
            topology.dead_letter_exchange, exchange_type="fanout", durable=True
        )
        channel.queue_declare(
            topology.dead_letter_queue, durable=True, arguments={"x-queue-type": "quorum"}
        )
        channel.queue_bind(topology.dead_letter_queue, topology.dead_letter_exchange)
        channel.queue_declare(
            topology.queue,
            durable=True,
            arguments={
                "x-queue-type": "quorum",
                "x-delivery-limit": topology.delivery_limit,
                "x-dead-letter-exchange": topology.dead_letter_exchange,
                # At-least-once dead-lettering requires rejecting publishes when the queue is
                # full; the relay then retries.
                "x-dead-letter-strategy": "at-least-once",
                "x-overflow": "reject-publish",
            },
        )
        channel.close()


class RabbitMqJobPublisher:
    """Publishes persistent jobs with publisher confirms; reconnects after a failure.

    Not thread-safe: use one publisher per thread.
    """

    def __init__(self, broker: RabbitMqBroker) -> None:
        self._broker = broker
        self._connection: BlockingConnection | None = None
        self._channel: BlockingChannel | None = None

    def publish(self, job: ProcessingJob) -> None:
        try:
            channel = self._open_channel()
            # Raises UnroutableError (mandatory) or NackError if the broker does not confirm.
            channel.basic_publish(
                exchange="",
                routing_key=self._broker.topology.queue,
                body=encode_job(job),
                properties=pika.BasicProperties(
                    content_type="application/json",
                    delivery_mode=pika.DeliveryMode.Persistent,
                ),
                mandatory=True,
            )
        except (AMQPError, OSError) as error:
            self.close()
            raise PublishFailed(
                f"RabbitMQ did not confirm the job: {type(error).__name__}"
            ) from None

    def _open_channel(self) -> BlockingChannel:
        if self._channel is None or not self._channel.is_open:
            self.close()
            self._connection = self._broker.connect()
            self._channel = self._connection.channel()
            self._channel.confirm_delivery()
        return self._channel

    def close(self) -> None:
        connection, self._connection, self._channel = self._connection, None, None
        if connection is not None and connection.is_open:
            try:
                connection.close()
            except (AMQPError, OSError):
                logger.debug("Closing the RabbitMQ connection failed")
