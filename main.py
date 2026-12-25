"""Scrape the help center and save every article as Markdown."""

import logging
import sys
from pathlib import Path

from src.converter import convert_article
from src.scraper import Article, ScrapeError, fetch_articles

logger = logging.getLogger(__name__)

ARTICLES_DIR = Path("data/articles")


def main() -> int:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    try:
        result = fetch_articles()
    except ScrapeError:
        logger.exception("Scrape failed")
        return 1

    ARTICLES_DIR.mkdir(parents=True, exist_ok=True)
    saved = sum(save_article(article) for article in result.articles)
    fetched = len(result.articles) + result.failed
    logger.info(
        "Run finished: fetched=%d saved=%d failed=%d", fetched, saved, fetched - saved
    )
    if saved == 0:
        logger.error("No article was saved")
        return 1
    return 0


def save_article(article: Article) -> bool:
    """Convert and save one article; log a failure instead of raising."""
    try:
        path = ARTICLES_DIR / f"{article.slug}.md"
        path.write_text(convert_article(article), encoding="utf-8", newline="\n")
    except Exception:  # One bad article must not stop the job
        logger.exception("Failed to save article id=%d", article.id)
        return False
    return True


if __name__ == "__main__":
    sys.exit(main())
