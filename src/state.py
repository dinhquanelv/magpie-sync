"""Compare the current articles with the files in the vector store."""

import hashlib
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

COMPLETED = "completed"
DEAD_STATUSES = ("failed", "cancelled")  # Never searchable


@dataclass(frozen=True)
class RemoteFile:
    file_id: str
    article_id: int | None  # None: the file was not uploaded by this job
    content_hash: str | None
    status: str


@dataclass(frozen=True)
class Delta:
    added: list[int]
    updated: list[int]
    skipped: list[int]
    dead: list[str]  # File ids to remove right away
    stale: dict[int, list[str]]  # Remove once the current version is completed
    missing: list[int]  # In the store but not in the scrape: only reported
    unmanaged: list[str]  # Files without our attributes: never touched


def hash_content(markdown: str) -> str:
    """Return the SHA-256 hash of an article's final Markdown."""
    return hashlib.sha256(markdown.encode("utf-8")).hexdigest()


def compute_delta(current: Mapping[int, str], remote: Iterable[RemoteFile]) -> Delta:
    """Decide what to upload, skip and remove.

    `current` maps article ids to content hashes. If several completed files have
    the current hash, the first one in `remote` is kept.
    """
    dead: list[str] = []
    unmanaged: list[str] = []
    live: defaultdict[int, list[RemoteFile]] = defaultdict(list)
    for file in remote:
        if file.article_id is None or file.content_hash is None:
            unmanaged.append(file.file_id)
        elif file.status in DEAD_STATUSES:
            dead.append(file.file_id)
        else:
            live[file.article_id].append(file)

    added: list[int] = []
    updated: list[int] = []
    skipped: list[int] = []
    stale: dict[int, list[str]] = {}
    for article_id, content_hash in current.items():
        files = live.get(article_id, [])
        completed = [file for file in files if file.status == COMPLETED]
        synced = next((f for f in completed if f.content_hash == content_hash), None)
        if synced:
            skipped.append(article_id)
        elif completed:
            updated.append(article_id)
        else:
            added.append(article_id)
        old_ids = [file.file_id for file in files if file is not synced]
        if old_ids:
            stale[article_id] = old_ids

    return Delta(
        added=added,
        updated=updated,
        skipped=skipped,
        dead=dead,
        stale=stale,
        missing=[article_id for article_id in live if article_id not in current],
        unmanaged=unmanaged,
    )
