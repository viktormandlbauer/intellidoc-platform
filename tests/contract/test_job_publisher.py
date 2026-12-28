"""Contract of the JobPublisher port (ADR-0007), in memory and with RabbitMQ.

The RabbitMQ variant uses queues with a unique prefix per test and also checks the topology:
persistent JSON messages, and dead-lettering after the delivery limit.
"""

import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from uuid import uuid4

import pika
import pytest

from intellidoc_platform.adapters.outbound.memory.processing import InMemoryJobPublisher
from intellidoc_platform.adapters.outbound.queue.rabbitmq import (
    QueueTopology,
    RabbitMqBroker,
    RabbitMqJobPublisher,
    decode_job,
    encode_job,
)
from intellidoc_platform.application.ports import JobPublisher, PublishFailed
from intellidoc_platform.domain.documents import JobKind, ProcessingJob


@dataclass
class Subject:
    publisher: JobPublisher
    take: Callable[[], ProcessingJob | None]
    """The next published job as a consumer receives it, or None if there is none."""
    make_unreachable: Callable[[], JobPublisher]
    """A publisher of the same kind whose broker cannot be reached."""


def _topology(delivery_limit: int = 5) -> QueueTopology:
    prefix = f"contract-{uuid4().hex[:12]}"
    return QueueTopology(
        queue=f"{prefix}.process",
        dead_letter_exchange=f"{prefix}.dlx",
        dead_letter_queue=f"{prefix}.dead",
        delivery_limit=delivery_limit,
    )


def _delete(url: str, topology: QueueTopology) -> None:
    connection = pika.BlockingConnection(pika.URLParameters(url))
    channel = connection.channel()
    channel.queue_delete(topology.queue)
    channel.queue_delete(topology.dead_letter_queue)
    channel.exchange_delete(topology.dead_letter_exchange)
    connection.close()


@pytest.fixture(params=["memory", pytest.param("rabbitmq", marks=pytest.mark.rabbitmq)])
def subject(request: pytest.FixtureRequest) -> Iterator[Subject]:
    if request.param == "memory":
        memory = InMemoryJobPublisher()

        def unreachable_memory() -> JobPublisher:
            other = InMemoryJobPublisher()
            other.available = False
            return other

        yield Subject(memory, memory.take, unreachable_memory)
        return
    url: str = request.getfixturevalue("amqp_url")
    topology = _topology()
    broker = RabbitMqBroker(url, topology)
    publisher = RabbitMqJobPublisher(broker)
    consumer = broker.connect()
    channel = consumer.channel()

    def take() -> ProcessingJob | None:
        method, _, body = channel.basic_get(topology.queue, auto_ack=True)
        return None if method is None else decode_job(body)

    def unreachable_rabbitmq() -> JobPublisher:
        # Port 1 on localhost: nothing listens there.
        return RabbitMqJobPublisher(RabbitMqBroker("amqp://guest:guest@127.0.0.1:1/%2F", topology))

    yield Subject(publisher, take, unreachable_rabbitmq)
    publisher.close()
    consumer.close()
    _delete(url, topology)


def test_published_jobs_are_received_in_order(subject: Subject) -> None:
    jobs = [ProcessingJob(uuid4(), 1), ProcessingJob(uuid4(), 3)]

    for job in jobs:
        subject.publisher.publish(job)

    assert [subject.take(), subject.take(), subject.take()] == [*jobs, None]


def test_an_unreachable_broker_raises_publish_failed(subject: Subject) -> None:
    publisher = subject.make_unreachable()

    with pytest.raises(PublishFailed):
        publisher.publish(ProcessingJob(uuid4(), 1))
    publisher.close()


def test_the_message_format_round_trips_and_rejects_malformed_messages() -> None:
    job = ProcessingJob(uuid4(), 7)

    assert decode_job(encode_job(job)) == job
    extract = ProcessingJob(uuid4(), 2, JobKind.EXTRACT)
    assert decode_job(encode_job(extract)) == extract
    # Messages published before job kinds existed are processing jobs (ADR-0019).
    legacy = json.dumps({"document_id": str(job.document_id), "enqueue_generation": 7})
    assert decode_job(legacy.encode()) == job
    for body in [
        b"not json",
        b"[]",
        b'{"document_id": "x", "enqueue_generation": 1}',
        json.dumps({"document_id": str(uuid4()), "enqueue_generation": 0}).encode(),
        json.dumps({"document_id": str(uuid4()), "enqueue_generation": True}).encode(),
        json.dumps({"document_id": str(uuid4())}).encode(),
        json.dumps({"document_id": str(uuid4()), "enqueue_generation": 1, "kind": "x"}).encode(),
    ]:
        with pytest.raises(ValueError, match="malformed processing job"):
            decode_job(body)


@pytest.mark.rabbitmq
def test_rabbitmq_messages_are_persistent_json(amqp_url: str) -> None:
    topology = _topology()
    broker = RabbitMqBroker(amqp_url, topology)
    publisher = RabbitMqJobPublisher(broker)
    job = ProcessingJob(uuid4(), 2)
    try:
        publisher.publish(job)
        connection = broker.connect()
        method, properties, body = connection.channel().basic_get(topology.queue, auto_ack=True)
        connection.close()
    finally:
        publisher.close()
        _delete(amqp_url, topology)

    assert method is not None
    assert properties.delivery_mode == pika.DeliveryMode.Persistent.value
    assert properties.content_type == "application/json"
    assert decode_job(body) == job


@pytest.mark.rabbitmq
def test_rabbitmq_publisher_reconnects_after_the_connection_was_lost(amqp_url: str) -> None:
    topology = _topology()
    broker = RabbitMqBroker(amqp_url, topology)
    publisher = RabbitMqJobPublisher(broker)
    try:
        publisher.publish(ProcessingJob(uuid4(), 1))
        assert publisher._connection is not None
        publisher._connection.close()  # as if the broker had closed it

        publisher.publish(ProcessingJob(uuid4(), 1))
    finally:
        publisher.close()
        _delete(amqp_url, topology)


@pytest.mark.rabbitmq
def test_rabbitmq_dead_letters_a_job_returned_more_often_than_the_delivery_limit(
    amqp_url: str,
) -> None:
    """ADR-0007: a worker that crashes before its claim, again and again.

    A crash is a channel closed without an ack; a nack with requeue does not count.
    """
    topology = _topology(delivery_limit=2)
    broker = RabbitMqBroker(amqp_url, topology)
    publisher = RabbitMqJobPublisher(broker)
    job = ProcessingJob(uuid4(), 1)
    connection = broker.connect()
    try:
        publisher.publish(job)
        # Declaring the topology again is idempotent.
        broker.declare(connection.channel())
        returned = 0
        dead_lettered = None
        for _ in range(20):
            channel = connection.channel()
            method, _, _ = channel.basic_get(topology.queue)
            if method is not None:
                channel.close()  # the consumer "crashes" holding the message
                returned += 1
                continue
            method, _, body = channel.basic_get(topology.dead_letter_queue, auto_ack=True)
            if method is not None:
                dead_lettered = decode_job(body)
                break
            connection.sleep(0.1)
    finally:
        connection.close()
        publisher.close()
        _delete(amqp_url, topology)

    assert dead_lettered == job
    assert returned == topology.delivery_limit + 1
