"""Scrape the help center and sync the articles with the vector store."""

import logging
import sys
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path

from openai import OpenAIError

from src.config import ConfigError, load_settings, read_api_key, read_log_bucket
from src.converter import convert_article
from src.run_log import capture_log, upload_run_log
from src.scraper import Article, ScrapeError, fetch_articles
from src.state import compute_delta, hash_content
from src.vector_store import (
    Document,
    create_client,
    estimate_chunks,
    find_or_create_store,
    list_files,
    sync,
)

logger = logging.getLogger(__name__)

ARTICLES_DIR = Path("data/articles")


def main() -> int:
    """Run the job, upload its log even if it failed, and return the exit code."""
    started_at = datetime.now(UTC)
    exit_code = 1
    with capture_log(read_api_key()) as log:
        try:
            exit_code = run()
        except Exception:
            logger.exception("Unexpected error")
        finally:
            upload_run_log(log.getvalue(), read_log_bucket(), started_at)
    return exit_code


def run() -> int:
    try:
        settings = load_settings()
    except ConfigError as error:
        logger.error("Invalid configuration: %s", error)
        return 1
    try:
        result = fetch_articles()
    except ScrapeError:
        logger.exception("Scrape failed")
        return 1

    documents = save_articles(result.articles)
    fetched = len(result.articles) + result.failed
    failed = fetched - len(documents)
    logger.info(
        "Articles saved: fetched=%d saved=%d failed=%d", fetched, len(documents), failed
    )
    if not documents:
        logger.error("No article was saved")
        return 1

    try:
        client = create_client(settings.api_key)
        store_id = find_or_create_store(client, settings.vector_store_name)
        remote_files = list_files(client, store_id)
    except OpenAIError as error:
        # Only the type: the message of a rejected key contains part of the key
        logger.error("Could not read the vector store: %s", type(error).__name__)
        return 1

    hashes = {article_id: doc.content_hash for article_id, doc in documents.items()}
    delta = compute_delta(hashes, remote_files)
    logger.info(
        "Changes found: added=%d updated=%d skipped=%d",
        len(delta.added),
        len(delta.updated),
        len(delta.skipped),
    )
    if delta.missing:
        logger.warning(
            "%d articles in the store were not scraped, kept", len(delta.missing)
        )
    if delta.unmanaged:
        logger.warning(
            "%d files in the store have no article id or hash, kept",
            len(delta.unmanaged),
        )

    synced = sync(client, store_id, documents, delta)
    completed = set(synced.completed)
    logger.info(
        "Run finished: added=%d updated=%d skipped=%d failed=%d "
        "files_embedded=%d chunks_embedded_estimate=%d",
        len(completed.intersection(delta.added)),
        len(completed.intersection(delta.updated)),
        len(delta.skipped),
        failed + len(synced.failed),
        len(completed),
        sum(estimate_chunks(documents[i].markdown) for i in completed),
    )
    if synced.failed and not completed:
        logger.error("Every upload failed")
        return 1
    return 0


def save_articles(articles: Iterable[Article]) -> dict[int, Document]:
    """Convert and save the articles; log a failure instead of raising."""
    ARTICLES_DIR.mkdir(parents=True, exist_ok=True)
    documents: dict[int, Document] = {}
    for article in articles:
        try:
            markdown = convert_article(article)
            path = ARTICLES_DIR / f"{article.slug}.md"
            path.write_text(markdown, encoding="utf-8", newline="\n")
        except Exception:  # One bad article must not stop the job
            logger.exception("Failed to save article id=%d", article.id)
            continue
        documents[article.id] = Document(
            article_id=article.id,
            slug=article.slug,
            markdown=markdown,
            content_hash=hash_content(markdown),
        )
    return documents


if __name__ == "__main__":
    sys.exit(main())
