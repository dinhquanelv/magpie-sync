"""Capture the log of a run and upload it to S3."""

import io
import logging
import re
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime

import boto3
from botocore.config import Config

logger = logging.getLogger(__name__)

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
QUIET_LOGGERS = ("httpx2", "botocore")  # One line per request or credential lookup
REDACTED = "[redacted]"
# API errors show part of a rejected key, for example sk-proj-****abcd
KEY_PATTERN = re.compile(r"\bsk-[\w*-]{8,}")

KEY_PREFIX = "logs"  # The only public prefix of the bucket
CONTENT_TYPE = "text/plain; charset=utf-8"  # Opens in a browser
CLIENT_CONFIG = Config(
    connect_timeout=5,
    read_timeout=10,
    retries={"mode": "standard", "total_max_attempts": 3},
)


class RedactingFormatter(logging.Formatter):
    """Remove the API key from the whole entry, including the traceback."""

    def __init__(self, secret: str) -> None:
        super().__init__(LOG_FORMAT)
        self._secret = secret

    def format(self, record: logging.LogRecord) -> str:
        text = super().format(record)
        if self._secret:
            text = text.replace(self._secret, REDACTED)
        return KEY_PATTERN.sub(REDACTED, text)


@contextmanager
def capture_log(secret: str) -> Iterator[io.StringIO]:
    """Log to stdout and to the returned buffer until the block ends."""
    buffer = io.StringIO()
    handlers = [logging.StreamHandler(sys.stdout), logging.StreamHandler(buffer)]
    root = logging.getLogger()
    previous_level = root.level
    root.setLevel(logging.INFO)
    for name in QUIET_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
    for handler in handlers:
        handler.setFormatter(RedactingFormatter(secret))
        root.addHandler(handler)
    try:
        yield buffer
    finally:
        for handler in handlers:
            root.removeHandler(handler)
        root.setLevel(previous_level)


def upload_run_log(text: str, bucket: str, started_at: datetime) -> None:
    """Upload the log as a dated file and as the latest one; never raise.

    `started_at` must be in UTC. Without a bucket, nothing is uploaded.
    """
    if not bucket:
        return
    dated_key = f"{KEY_PREFIX}/{started_at:%Y-%m-%dT%H%M%SZ}.log"
    body = text.encode("utf-8")
    try:
        client = boto3.client("s3", config=CLIENT_CONFIG)
        client.put_object(
            Bucket=bucket, Key=dated_key, Body=body, ContentType=CONTENT_TYPE
        )
        client.put_object(
            Bucket=bucket,
            Key=f"{KEY_PREFIX}/latest.log",
            Body=body,
            ContentType=CONTENT_TYPE,
            CacheControl="no-store",
        )
    except Exception as error:  # The log must not change the result of the run
        # Only the type: the message can contain the account id
        logger.error("Could not upload the run log: %s", type(error).__name__)
        return
    logger.info("Run log uploaded: %s", dated_key)
