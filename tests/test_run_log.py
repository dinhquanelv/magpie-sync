"""Tests for src/run_log.py, with a fake S3 client."""

import logging
from datetime import UTC, datetime
from typing import Any

import pytest

from src import run_log
from src.run_log import capture_log, upload_run_log

STARTED_AT = datetime(2026, 12, 25, 2, 0, 5, tzinfo=UTC)
logger = logging.getLogger("test")


class FakeS3:
    def __init__(self) -> None:
        self.objects: list[dict[str, Any]] = []
        self.error: Exception | None = None

    def put_object(self, **kwargs: Any) -> None:
        if self.error:
            raise self.error
        self.objects.append(kwargs)


@pytest.fixture
def s3(monkeypatch: pytest.MonkeyPatch) -> FakeS3:
    fake = FakeS3()
    monkeypatch.setattr(run_log.boto3, "client", lambda *args, **kwargs: fake)
    return fake


def test_uploads_a_dated_file_and_the_latest_one(s3: FakeS3) -> None:
    upload_run_log("line é\n", "bucket", STARTED_AT)

    dated, latest = s3.objects
    assert dated["Key"] == "logs/2026-12-25T020005Z.log"
    assert latest["Key"] == "logs/latest.log"
    assert latest["CacheControl"] == "no-store"
    for item in (dated, latest):
        assert item["Bucket"] == "bucket"
        assert item["Body"].decode("utf-8") == "line é\n"
        assert item["ContentType"] == "text/plain; charset=utf-8"


def test_without_a_bucket_no_client_is_created(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def fail(*args: object, **kwargs: object) -> None:
        raise AssertionError("must not create a client")

    monkeypatch.setattr(run_log.boto3, "client", fail)

    upload_run_log("text", "", STARTED_AT)

    assert caplog.records == []


def test_client_error_is_logged_without_its_message(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def fail(*args: object, **kwargs: object) -> None:
        raise ValueError("arn:aws:iam::123456789012:role/x")

    monkeypatch.setattr(run_log.boto3, "client", fail)

    upload_run_log("text", "bucket", STARTED_AT)

    assert "ValueError" in caplog.text
    assert "123456789012" not in caplog.text


def test_log_goes_to_stdout_and_to_the_buffer(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with capture_log("") as log:
        logger.info("hello")

    assert "INFO test: hello" in log.getvalue()
    assert capsys.readouterr().out == log.getvalue()


def test_a_second_run_does_not_repeat_lines(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with capture_log(""):
        logger.info("first")
    with capture_log("") as log:
        logger.info("second")

    assert "first" not in log.getvalue()
    assert log.getvalue().count("second") == 1
    assert capsys.readouterr().out.count("second") == 1


def test_the_key_is_removed_from_messages_and_tracebacks(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with capture_log("my-secret-key") as log:
        logger.error("Rejected: %s", "my-secret-key")
        try:
            raise ValueError("key my-secret-key, shown as sk-proj-****abcd")
        except ValueError:
            logger.exception("Failed")

    for text in (log.getvalue(), capsys.readouterr().out):
        assert "ValueError" in text
        assert "my-secret-key" not in text
        assert "abcd" not in text


def test_article_slugs_are_not_redacted() -> None:
    with capture_log("") as log:
        logger.info("360-Kiosk-mode-settings.md")

    assert "360-Kiosk-mode-settings.md" in log.getvalue()
