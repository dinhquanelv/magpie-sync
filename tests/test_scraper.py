"""Tests for src/scraper.py.

Only the HTTPS connection is faked, so the real retry policy runs. Nothing
reaches the network and time.sleep is recorded instead of executed.
"""

import io
import json
import logging
import time
from typing import Any

import pytest
from urllib3.connection import HTTPSConnection
from urllib3.response import HTTPResponse

from src.scraper import ScrapeError, fetch_articles

NEXT_URL = "https://support.optisigns.com/api/v2/help_center/en-us/articles"


class FakeServer:
    """Replies with queued responses and records requests and waits."""

    def __init__(self) -> None:
        self.requested_paths: list[str] = []
        self.waits: list[float] = []
        self._replies: list[tuple[int, dict[str, str], bytes]] = []

    def reply(
        self,
        body: Any = None,
        status: int = 200,
        headers: dict[str, str] | None = None,
        times: int = 1,
    ) -> None:
        reply = (status, headers or {}, json.dumps(body).encode())
        self._replies.extend([reply] * times)

    def next_response(self) -> HTTPResponse:
        assert self._replies, f"Unexpected request: {self.requested_paths[-1]}"
        status, headers, body = self._replies.pop(0)
        return HTTPResponse(
            body=io.BytesIO(body), status=status, headers=headers, preload_content=False
        )


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> FakeServer:
    fake = FakeServer()

    def connect(connection: HTTPSConnection) -> None:
        connection.is_verified = True

    def request(
        connection: HTTPSConnection, method: str, url: str, **kwargs: Any
    ) -> None:
        fake.requested_paths.append(url)

    monkeypatch.setattr(HTTPSConnection, "connect", connect)
    monkeypatch.setattr(HTTPSConnection, "request", request)
    monkeypatch.setattr(HTTPSConnection, "getresponse", lambda _: fake.next_response())
    monkeypatch.setattr(time, "sleep", fake.waits.append)
    return fake


def make_article(article_id: int, **overrides: Any) -> dict[str, Any]:
    return {
        "id": article_id,
        "title": f"Article {article_id}",
        "html_url": f"https://support.optisigns.com/hc/en-us/articles/{article_id}-Title",
        "body": "<p>Text</p>",
        "draft": False,
        "updated_at": "2026-12-01T00:00:00Z",
        **overrides,
    }


def make_page(*articles: dict[str, Any], next_cursor: str | None = None) -> dict[str, Any]:
    return {
        "articles": list(articles),
        "meta": {"has_more": next_cursor is not None},
        # Zendesk may still send a next link on the last page: has_more decides
        "links": {"next": f"{NEXT_URL}?page%5Bafter%5D={next_cursor or 'end'}"},
    }


def fetched_ids() -> list[int]:
    return [article.id for article in fetch_articles().articles]


def test_returns_articles_from_every_page(server: FakeServer) -> None:
    server.reply(make_page(make_article(1), make_article(2), next_cursor="aaa"))
    server.reply(make_page(make_article(3), next_cursor="bbb"))
    server.reply(make_page(make_article(4)))

    assert fetched_ids() == [1, 2, 3, 4]

    first, second, third = server.requested_paths
    assert first.endswith("/en-us/articles.json?page%5Bsize%5D=100")
    assert second.endswith("?page%5Bafter%5D=aaa")
    assert third.endswith("?page%5Bafter%5D=bbb")


def test_article_fields(server: FakeServer) -> None:
    url = "https://support.optisigns.com/hc/en-us/articles/42-How-to-Use-YouTube"
    body = '<h2 class="x">Hi</h2>\n<a href="/hc/en-us">link</a> '
    server.reply(make_page(make_article(42, title="YouTube", html_url=url, body=body)))

    [article] = fetch_articles().articles

    assert article.id == 42
    assert article.title == "YouTube"
    assert article.slug == "42-How-to-Use-YouTube"
    assert article.url == url
    assert article.body_html == body


def test_429_waits_for_retry_after_then_succeeds(server: FakeServer) -> None:
    server.reply(status=429, headers={"Retry-After": "7"})
    server.reply(make_page(make_article(1)))

    assert fetched_ids() == [1]
    assert server.waits == [7]
    assert len(server.requested_paths) == 2


def test_repeated_503_raises_instead_of_returning_a_partial_list(
    server: FakeServer,
) -> None:
    server.reply(make_page(make_article(1), next_cursor="aaa"))
    server.reply(status=503, times=50)

    with pytest.raises(ScrapeError):
        fetch_articles()

    second_page_requests = server.requested_paths[1:]
    assert len(second_page_requests) > 1
    assert all(path.endswith("=aaa") for path in second_page_requests)
    assert server.waits, "retries must back off"


def test_404_fails_without_retrying(server: FakeServer) -> None:
    server.reply(status=404)

    with pytest.raises(ScrapeError):
        fetch_articles()

    assert len(server.requested_paths) == 1
    assert server.waits == []


@pytest.mark.parametrize(
    "overrides",
    [{"draft": True}, {"body": None}, {"body": ""}, {"body": " \n "}],
    ids=["draft", "null body", "empty body", "whitespace body"],
)
def test_drafts_and_empty_articles_are_skipped(
    server: FakeServer, caplog: pytest.LogCaptureFixture, overrides: dict[str, Any]
) -> None:
    caplog.set_level(logging.INFO)
    server.reply(make_page(make_article(1), make_article(2, **overrides), make_article(3)))

    assert fetched_ids() == [1, 3]
    assert "skipped=1 failed=0" in caplog.text


@pytest.mark.parametrize("field", ["id", "title", "html_url", "body", "draft"])
def test_malformed_article_is_counted_and_the_rest_returned(
    server: FakeServer, caplog: pytest.LogCaptureFixture, field: str
) -> None:
    caplog.set_level(logging.INFO)
    malformed = make_article(2)
    del malformed[field]
    server.reply(make_page(make_article(1), malformed, make_article(3)))

    result = fetch_articles()

    assert [article.id for article in result.articles] == [1, 3]
    assert result.failed == 1
    assert "skipped=0 failed=1" in caplog.text


def test_duplicate_articles_are_returned_once(server: FakeServer) -> None:
    server.reply(make_page(make_article(1), make_article(2), next_cursor="aaa"))
    server.reply(make_page(make_article(2), make_article(3)))

    assert fetched_ids() == [1, 2, 3]
