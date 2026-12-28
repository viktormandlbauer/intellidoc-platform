import logging


def configure_logging(level: str) -> None:
    """Plain-text logs to stderr. Never log passwords, tokens, API keys or document text."""
    logging.basicConfig(
        level=level.upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # pika logs every connection and channel at INFO; its warnings and errors are enough.
    logging.getLogger("pika").setLevel(max(logging.WARNING, logging.getLogger().level))
