"""Tests for main.py: exit codes and the final summary."""

import logging
from pathlib import Path
from typing import Any

import pytest
from openai import OpenAIError

import main
from src import run_log
from src.scraper import Article, ScrapeError, ScrapeResult
from src.state import Delta, RemoteFile, hash_content
from src.vector_store import Document, SyncResult


class FakeStore:
    """Stands in for the vector store: every upload completes unless told to fail."""

    def __init__(self) -> None:
        self.files: list[RemoteFile] = []
        self.failing: set[int] = set()
        self.uploaded: list[int] = []

    def sync(
        self, client: object, store_id: str, documents: dict[int, Document], delta: Delta
    ) -> SyncResult:
        self.uploaded = delta.added + delta.updated
        return SyncResult(
            completed=[i for i in self.uploaded if i not in self.failing],
            failed=[i for i in self.uploaded if i in self.failing],
        )

    def add_file(self, article_id: int, content_hash: str | None = None) -> None:
        if content_hash is None:
            markdown = main.convert_article(make_article(article_id))
            content_hash = hash_content(markdown)
        self.files.append(
            RemoteFile(f"file-{article_id}", article_id, content_hash, "completed")
        )


@pytest.fixture(autouse=True)
def store(monkeypatch: pytest.MonkeyPatch) -> FakeStore:
    fake = FakeStore()
    monkeypatch.setenv("API_KEY", "test-key")
    monkeypatch.delenv("LOG_BUCKET", raising=False)
    monkeypatch.setattr(main, "find_or_create_store", lambda client, name: "store-1")
    monkeypatch.setattr(main, "list_files", lambda client, store_id: fake.files)
    monkeypatch.setattr(main, "sync", fake.sync)
    return fake


@pytest.fixture(autouse=True)
def articles_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "articles"
    monkeypatch.setattr(main, "ARTICLES_DIR", path)
    return path


def make_article(article_id: int) -> Article:
    return Article(
        id=article_id,
        title=f"Article {article_id}",
        slug=f"{article_id}-Title",
        url=f"https://support.optisigns.com/hc/en-us/articles/{article_id}-Title",
        body_html="<p>Text</p>",
        updated_at="2026-12-01T00:00:00Z",
    )


def mock_scrape(monkeypatch: pytest.MonkeyPatch, *ids: int, failed: int = 0) -> None:
    result = ScrapeResult(articles=[make_article(i) for i in ids], failed=failed)
    monkeypatch.setattr(main, "fetch_articles", lambda: result)


def fail_conversion(monkeypatch: pytest.MonkeyPatch, *ids: int) -> None:
    convert = main.convert_article

    def convert_or_fail(article: Article) -> str:
        if article.id in ids:
            raise ValueError("broken article")
        return convert(article)

    monkeypatch.setattr(main, "convert_article", convert_or_fail)


def test_exits_0_when_some_articles_fail(
    articles_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    mock_scrape(monkeypatch, 1, 2, 3, failed=2)
    fail_conversion(monkeypatch, 2)

    assert main.main() == 0
    assert {path.name for path in articles_dir.iterdir()} == {"1-Title.md", "3-Title.md"}
    assert "fetched=5 saved=2 failed=3" in caplog.text


def test_exits_1_when_every_article_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    mock_scrape(monkeypatch, 1, 2)
    fail_conversion(monkeypatch, 1, 2)

    assert main.main() == 1


def test_exits_1_when_there_are_no_articles(monkeypatch: pytest.MonkeyPatch) -> None:
    mock_scrape(monkeypatch)

    assert main.main() == 1


def test_exits_1_when_the_scrape_fails(
    articles_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail() -> ScrapeResult:
        raise ScrapeError("page 2 failed")

    monkeypatch.setattr(main, "fetch_articles", fail)

    assert main.main() == 1
    assert not articles_dir.exists()


def test_missing_api_key_exits_1_before_scraping(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail() -> ScrapeResult:
        raise AssertionError("must not scrape")

    monkeypatch.delenv("API_KEY")
    monkeypatch.setattr(main, "fetch_articles", fail)

    assert main.main() == 1


def test_summary_counts_and_exit_0_when_some_uploads_fail(
    store: FakeStore, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    mock_scrape(monkeypatch, 1, 2, 3, 4, 5, failed=1)
    fail_conversion(monkeypatch, 5)
    store.add_file(1)
    store.add_file(2, "old")
    store.failing = {4}

    assert main.main() == 0
    assert store.uploaded == [3, 4, 2]
    # Failed: one not parsed, one not converted, one not uploaded
    assert (
        "added=1 updated=1 skipped=1 failed=3 files_embedded=2 "
        "chunks_embedded_estimate=2" in caplog.messages[-1]
    )


def test_exits_0_when_everything_is_skipped(
    store: FakeStore, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    mock_scrape(monkeypatch, 1, 2)
    store.add_file(1)
    store.add_file(2)

    assert main.main() == 0
    assert store.uploaded == []
    assert "added=0 updated=0 skipped=2 failed=0" in caplog.messages[-1]


def test_exits_1_when_every_upload_fails(
    store: FakeStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    mock_scrape(monkeypatch, 1, 2, 3)
    store.add_file(1)
    store.failing = {2, 3}

    assert main.main() == 1


def test_store_error_exits_1_without_uploading(
    store: FakeStore, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def fail(client: object, store_id: str) -> list[RemoteFile]:
        raise OpenAIError("Incorrect API key provided: test-key")

    mock_scrape(monkeypatch, 1)
    monkeypatch.setattr(main, "list_files", fail)

    assert main.main() == 1
    assert store.uploaded == []
    assert "test-key" not in caplog.text


class FakeS3:
    def __init__(self) -> None:
        self.logs: dict[str, str] = {}
        self.failing = False

    def put_object(self, **kwargs: Any) -> None:
        if self.failing:
            raise OSError("S3 is down")
        self.logs[kwargs["Key"]] = kwargs["Body"].decode("utf-8")


@pytest.fixture
def s3(monkeypatch: pytest.MonkeyPatch) -> FakeS3:
    fake = FakeS3()
    monkeypatch.setenv("LOG_BUCKET", "bucket")
    monkeypatch.setattr(run_log.boto3, "client", lambda *args, **kwargs: fake)
    return fake


def test_log_of_a_successful_run_is_uploaded(
    s3: FakeS3, monkeypatch: pytest.MonkeyPatch
) -> None:
    mock_scrape(monkeypatch, 1)

    assert main.main() == 0
    assert len(s3.logs) == 2
    assert "Run finished: added=1" in s3.logs["logs/latest.log"]


def test_log_of_a_run_without_an_api_key_is_uploaded(
    s3: FakeS3, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("API_KEY")

    assert main.main() == 1
    assert "API_KEY environment variable is required" in s3.logs["logs/latest.log"]


def test_log_of_a_failed_scrape_is_uploaded(
    s3: FakeS3, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail() -> ScrapeResult:
        raise ScrapeError("page 2 failed")

    monkeypatch.setattr(main, "fetch_articles", fail)

    assert main.main() == 1
    assert "page 2 failed" in s3.logs["logs/latest.log"]


def test_unexpected_error_exits_1_and_its_log_is_uploaded(
    s3: FakeS3, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail() -> ScrapeResult:
        raise RuntimeError("bug near test-key")

    monkeypatch.setattr(main, "fetch_articles", fail)

    assert main.main() == 1
    log = s3.logs["logs/latest.log"]
    assert "RuntimeError: bug near [redacted]" in log
    assert "test-key" not in log


@pytest.mark.parametrize(("ids", "exit_code"), [((1,), 0), ((), 1)])
def test_upload_error_does_not_change_the_exit_code(
    s3: FakeS3,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    ids: tuple[int, ...],
    exit_code: int,
) -> None:
    s3.failing = True
    mock_scrape(monkeypatch, *ids)

    assert main.main() == exit_code
    assert "Could not upload the run log: OSError" in caplog.text
