"""Fetch help center articles from the public Zendesk API."""

import logging
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

logger = logging.getLogger(__name__)

ARTICLES_URL = "https://support.optisigns.com/api/v2/help_center/en-us/articles.json"
PAGE_SIZE = 100
TIMEOUT_SECONDS = (5, 30)  # connect, read
MAX_RETRIES = 5
BACKOFF_FACTOR = 0.5
RETRY_STATUSES = (429, 500, 502, 503, 504)


class ScrapeError(Exception):
    """The article list could not be fetched completely."""


@dataclass(frozen=True)
class Article:
    id: int  # Identity: stays the same when the title changes
    title: str
    slug: str  # Used for the file name only: changes with the title
    url: str
    body_html: str
    updated_at: str


@dataclass(frozen=True)
class ScrapeResult:
    articles: list[Article]
    failed: int  # Articles that could not be parsed


def create_session() -> requests.Session:
    """Return a session that retries connection errors, 429 and 5xx responses."""
    retry = Retry(
        total=MAX_RETRIES,
        backoff_factor=BACKOFF_FACTOR,
        status_forcelist=RETRY_STATUSES,
        allowed_methods=("GET",),
        respect_retry_after_header=True,
    )
    session = requests.Session()
    session.mount("https://", HTTPAdapter(max_retries=retry))
    return session


def fetch_articles(session: requests.Session | None = None) -> ScrapeResult:
    """Return every published article that has a body.

    Raises ScrapeError if any page cannot be fetched, so that a partial list is
    never mistaken for a full scrape.
    """
    articles: dict[int, Article] = {}
    skipped = failed = duplicates = 0

    for raw in _iter_raw_articles(session or create_session()):
        try:
            if _should_skip(raw):
                skipped += 1
                logger.info("Skipped draft or empty article id=%s", raw["id"])
                continue
            article = _parse_article(raw)
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            failed += 1
            article_id = raw.get("id") if isinstance(raw, dict) else None
            logger.error("Failed to parse article id=%s: %r", article_id, error)
            continue
        if article.id in articles:
            duplicates += 1
        articles[article.id] = article

    logger.info(
        "Scrape finished: parsed=%d skipped=%d failed=%d duplicates=%d",
        len(articles),
        skipped,
        failed,
        duplicates,
    )
    return ScrapeResult(articles=list(articles.values()), failed=failed)


def _iter_raw_articles(session: requests.Session) -> Iterator[Any]:
    """Yield raw articles from every page, following the cursor links."""
    url = ARTICLES_URL
    params: dict[str, int] | None = {"page[size]": PAGE_SIZE}
    page_number = 1

    while True:
        page = _fetch_page(session, url, params)
        try:
            raw_articles = page["articles"]
            has_more = page["meta"]["has_more"]
            next_url = page["links"]["next"] if has_more else None
        except (KeyError, TypeError) as error:
            raise ScrapeError(f"Unexpected response for page {page_number}") from error
        if has_more and not next_url:
            raise ScrapeError(f"Page {page_number} has no link to the next page")

        logger.info("Fetched page %d: %d articles", page_number, len(raw_articles))
        yield from raw_articles

        if not next_url:
            return
        url, params = next_url, None  # The next link already carries the query
        page_number += 1


def _fetch_page(
    session: requests.Session, url: str, params: dict[str, int] | None
) -> Any:
    try:
        response = session.get(url, params=params, timeout=TIMEOUT_SECONDS)
        response.raise_for_status()
        return response.json()
    except requests.RequestException as error:
        raise ScrapeError(f"Could not fetch {url}: {error}") from error


def _should_skip(raw: dict[str, Any]) -> bool:
    return raw["draft"] or not (raw["body"] or "").strip()


def _parse_article(raw: dict[str, Any]) -> Article:
    url = raw["html_url"]
    slug = urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1]
    if not slug:
        raise ValueError(f"No slug in URL {url!r}")
    return Article(
        id=int(raw["id"]),
        title=raw["title"].strip(),
        slug=slug,
        url=url,
        body_html=raw["body"],
        updated_at=raw["updated_at"],
    )
