"""Tests for main.py: exit codes and the final summary."""

import logging
from pathlib import Path

import pytest

import main
from src.scraper import Article, ScrapeError, ScrapeResult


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
