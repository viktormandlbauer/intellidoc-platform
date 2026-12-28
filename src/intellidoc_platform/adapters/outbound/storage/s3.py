"""ObjectStore over the S3 API, used with RustFS (ADR-0011).

Only basic operations (put, streamed get, head, delete) are used, so any S3-compatible store can
replace RustFS by configuration.
"""

import logging
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from botocore.response import StreamingBody

from intellidoc_platform.application.ports import ObjectNotFound, StoredObject
from intellidoc_platform.domain.errors import ServiceUnavailable

if TYPE_CHECKING:
    from mypy_boto3_s3.client import S3Client

logger = logging.getLogger(__name__)

CHUNK_BYTES = 64 * 1024
# Seconds; an unreachable store fails requests quickly instead of hanging.
CONNECT_TIMEOUT_SECONDS = 3
READ_TIMEOUT_SECONDS = 60
_MISSING = {"404", "NoSuchKey", "NotFound"}


def _unavailable(error: Exception) -> ServiceUnavailable:
    # Only the error type: messages can contain endpoint details.
    logger.warning("Object store request failed: %s", type(error).__name__)
    return ServiceUnavailable("The object store cannot be reached.")


def _is_missing(error: ClientError) -> bool:
    return str(error.response.get("Error", {}).get("Code", "")) in _MISSING


class S3ObjectStore:
    def __init__(
        self,
        *,
        endpoint_url: str,
        access_key_id: str,
        secret_access_key: str,
        bucket: str,
        region: str = "us-east-1",
        max_attempts: int = 3,
    ) -> None:
        config = Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"},
            connect_timeout=CONNECT_TIMEOUT_SECONDS,
            read_timeout=READ_TIMEOUT_SECONDS,
            retries={"max_attempts": max_attempts, "mode": "standard"},
            # Checksums only where S3 requires them: S3-compatible stores differ in support.
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
        )
        self._client: S3Client = boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            aws_access_key_id=access_key_id,
            aws_secret_access_key=secret_access_key,
            region_name=region,
            config=config,
        )
        self._bucket = bucket

    def ensure_bucket(self) -> None:
        """Create the bucket if it does not exist; run by the migration job."""
        try:
            self._client.head_bucket(Bucket=self._bucket)
            return
        except ClientError as error:
            if not _is_missing(error):
                raise _unavailable(error) from None
        except BotoCoreError as error:
            raise _unavailable(error) from None
        try:
            self._client.create_bucket(Bucket=self._bucket)
        except ClientError as error:
            code = error.response.get("Error", {}).get("Code")
            if code not in {"BucketAlreadyOwnedByYou", "BucketAlreadyExists"}:
                raise _unavailable(error) from None
        except BotoCoreError as error:
            raise _unavailable(error) from None
        logger.info("Created bucket %s", self._bucket)

    def put(self, key: str, source: Path, *, content_type: str) -> None:
        try:
            with source.open("rb") as body:
                self._client.put_object(
                    Bucket=self._bucket,
                    Key=key,
                    Body=body,
                    ContentLength=source.stat().st_size,
                    ContentType=content_type,
                )
        except (BotoCoreError, ClientError) as error:
            raise _unavailable(error) from None

    def get(self, key: str) -> StoredObject:
        try:
            response = self._client.get_object(Bucket=self._bucket, Key=key)
        except ClientError as error:
            if _is_missing(error):
                raise ObjectNotFound(key) from None
            raise _unavailable(error) from None
        except BotoCoreError as error:
            raise _unavailable(error) from None
        return StoredObject(size_bytes=response["ContentLength"], chunks=_stream(response["Body"]))

    def head(self, key: str) -> int | None:
        try:
            response = self._client.head_object(Bucket=self._bucket, Key=key)
        except ClientError as error:
            if _is_missing(error):
                return None
            raise _unavailable(error) from None
        except BotoCoreError as error:
            raise _unavailable(error) from None
        return response["ContentLength"]

    def delete(self, key: str) -> None:
        try:
            self._client.delete_object(Bucket=self._bucket, Key=key)
        except (BotoCoreError, ClientError) as error:
            raise _unavailable(error) from None


def _stream(body: StreamingBody) -> Iterator[bytes]:
    """Yield the body in chunks and close the connection when done or abandoned."""
    try:
        yield from body.iter_chunks(CHUNK_BYTES)
    finally:
        body.close()
