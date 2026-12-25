"""Tests for src/state.py: which articles are uploaded, skipped and removed."""

import pytest

from src.converter import convert_article
from src.scraper import Article
from src.state import RemoteFile, compute_delta, hash_content


def remote(
    file_id: str,
    article_id: int | None = 1,
    content_hash: str | None = "current",
    status: str = "completed",
) -> RemoteFile:
    return RemoteFile(file_id, article_id, content_hash, status)


def test_detects_added_updated_and_skipped_articles() -> None:
    delta = compute_delta(
        {1: "current", 2: "changed", 3: "new"},
        [remote("file-1", 1), remote("file-2", 2, "old")],
    )

    assert delta.added == [3]
    assert delta.updated == [2]
    assert delta.skipped == [1]
    assert delta.stale == {2: ["file-2"]}
    assert delta.dead == []


def test_one_current_file_is_kept_when_an_article_has_several() -> None:
    delta = compute_delta(
        {1: "current"},
        [remote("old", content_hash="old"), remote("first"), remote("second")],
    )

    assert delta.skipped == [1]
    assert delta.stale == {1: ["old", "second"]}


def test_all_old_files_are_replaced_when_none_is_current() -> None:
    delta = compute_delta(
        {1: "current"},
        [remote("old-1", content_hash="a"), remote("old-2", content_hash="b")],
    )

    assert delta.updated == [1]
    assert delta.stale == {1: ["old-1", "old-2"]}


@pytest.mark.parametrize("status", ["failed", "cancelled"])
def test_failed_upload_is_retried_and_its_file_is_dead(status: str) -> None:
    delta = compute_delta({1: "current"}, [remote("bad", status=status)])

    assert delta.added == [1]
    assert delta.dead == ["bad"]
    assert delta.stale == {}


@pytest.mark.parametrize("status", ["failed", "cancelled"])
def test_failed_update_keeps_the_old_version_until_replaced(status: str) -> None:
    delta = compute_delta(
        {1: "current"},
        [remote("bad", status=status), remote("old", content_hash="old")],
    )

    assert delta.updated == [1]
    assert delta.dead == ["bad"]
    assert delta.stale == {1: ["old"]}


@pytest.mark.parametrize("status", ["failed", "cancelled"])
def test_dead_files_of_skipped_and_missing_articles_are_removed(status: str) -> None:
    delta = compute_delta(
        {1: "current"},
        [remote("good"), remote("bad-1", status=status), remote("bad-2", 2, status=status)],
    )

    assert delta.skipped == [1]
    assert delta.dead == ["bad-1", "bad-2"]
    assert delta.stale == {}


def test_in_progress_file_does_not_count_as_synced() -> None:
    delta = compute_delta({1: "current"}, [remote("busy", status="in_progress")])

    assert delta.added == [1]
    assert delta.dead == []
    assert delta.stale == {1: ["busy"]}


def test_files_without_our_attributes_are_never_removed() -> None:
    delta = compute_delta(
        {1: "current"},
        [
            remote("no-id", article_id=None),
            remote("no-hash", content_hash=None),
            remote("failed", article_id=None, content_hash=None, status="failed"),
        ],
    )

    assert delta.unmanaged == ["no-id", "no-hash", "failed"]
    assert delta.added == [1]
    assert delta.dead == []
    assert delta.stale == {}


def test_article_missing_from_the_scrape_is_reported_but_not_removed() -> None:
    delta = compute_delta({1: "current"}, [remote("file-1"), remote("file-2", 2)])

    assert delta.missing == [2]
    assert delta.dead == []
    assert delta.stale == {}


def test_slug_change_is_an_update_of_the_same_article() -> None:
    def content_hash(slug: str) -> str:
        url = f"https://support.optisigns.com/hc/en-us/articles/{slug}"
        article = Article(1, "Title", slug, url, "<p>Text</p>", "2026-12-01T00:00:00Z")
        return hash_content(convert_article(article))

    delta = compute_delta(
        {1: content_hash("1-New-Title")},
        [remote("file-1", content_hash=content_hash("1-Old-Title"))],
    )

    assert delta.added == []
    assert delta.updated == [1]
    assert delta.stale == {1: ["file-1"]}


def test_hash_changes_only_with_the_content() -> None:
    assert hash_content("# Título\n") == hash_content("# Título\n")
    assert hash_content("# Título\n") != hash_content("# Titulo\n")
