"""Keep an OpenAI vector store in sync with the articles."""

import logging
import math
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

import openai
from openai import OpenAI
from openai.types.vector_stores import VectorStoreFile
from openai.types.vector_stores.file_batch_create_params import File as BatchFile

from src.state import COMPLETED, DEAD_STATUSES, Delta, RemoteFile

logger = logging.getLogger(__name__)

# Changing the chunk settings does not change the hashes: use a new store
MAX_CHUNK_TOKENS = 2400
CHUNK_OVERLAP_TOKENS = 300
CHARS_PER_TOKEN = 4  # Estimate

MAX_RETRIES = 5
TIMEOUT_SECONDS = 60
PAGE_SIZE = 100
GROUP_SIZE = 50
POLL_SECONDS = 2
GROUP_DEADLINE_SECONDS = 600


@dataclass(frozen=True)
class Document:
    article_id: int
    slug: str
    markdown: str
    content_hash: str


@dataclass(frozen=True)
class SyncResult:
    completed: list[int] = field(default_factory=list)  # Article ids
    failed: list[int] = field(default_factory=list)


def create_client(api_key: str) -> OpenAI:
    return OpenAI(api_key=api_key, max_retries=MAX_RETRIES, timeout=TIMEOUT_SECONDS)


def find_or_create_store(client: OpenAI, name: str) -> str:
    """Return the id of the store with this name; the oldest one if there are several."""
    stores = client.vector_stores.list(limit=PAGE_SIZE, order="asc")
    ids = [store.id for store in stores if store.name == name]
    if len(ids) > 1:
        logger.warning("Found %d vector stores named %s, using the oldest", len(ids), name)
    if ids:
        return ids[0]
    store = client.vector_stores.create(name=name)
    logger.info("Created vector store %s (%s)", name, store.id)
    return store.id


def list_files(client: OpenAI, store_id: str) -> list[RemoteFile]:
    """Return every file in the store, newest first."""
    files = client.vector_stores.files.list(store_id, limit=PAGE_SIZE, order="desc")
    return [_to_remote_file(file) for file in files]


def sync(
    client: OpenAI, store_id: str, documents: Mapping[int, Document], delta: Delta
) -> SyncResult:
    """Upload the delta, and remove each old version once it has been replaced."""
    remove_files(client, store_id, delta.dead)
    for article_id in delta.skipped:
        remove_files(client, store_id, delta.stale.get(article_id, []))

    result = SyncResult()
    pending = [documents[article_id] for article_id in delta.added + delta.updated]
    for start in range(0, len(pending), GROUP_SIZE):
        group = pending[start : start + GROUP_SIZE]
        completed = _upload_group(client, store_id, group)
        for document in group:
            if document.article_id not in completed:
                result.failed.append(document.article_id)
                continue
            result.completed.append(document.article_id)
            remove_files(client, store_id, delta.stale.get(document.article_id, []))
        logger.info(
            "Uploaded %d of %d articles, failed=%d",
            len(result.completed),
            len(pending),
            len(result.failed),
        )
    return result


def remove_files(client: OpenAI, store_id: str, file_ids: Iterable[str]) -> None:
    """Delete each File and its store entry; the next run retries any failure."""
    for file_id in file_ids:
        try:
            # Entry last: while it is listed, the next run can still find the File
            _delete_file(client, file_id)
            _detach_file(client, store_id, file_id)
        except openai.OpenAIError as error:
            logger.error("Failed to remove file %s: %s", file_id, _describe(error))


def estimate_chunks(markdown: str) -> int:
    """Estimate the number of chunks, because the API does not return it."""
    tokens = len(markdown) / CHARS_PER_TOKEN
    if tokens <= MAX_CHUNK_TOKENS:
        return 1
    step = MAX_CHUNK_TOKENS - CHUNK_OVERLAP_TOKENS
    return 1 + math.ceil((tokens - MAX_CHUNK_TOKENS) / step)


def _upload_group(client: OpenAI, store_id: str, group: list[Document]) -> set[int]:
    """Upload one group and return the ids of the articles that are completed."""
    uploaded: dict[str, Document] = {}
    for document in group:
        try:
            file = client.files.create(
                file=(f"{document.slug}.md", document.markdown.encode("utf-8")),
                purpose="assistants",
            )
        except openai.OpenAIError as error:
            logger.error(
                "Failed to upload article id=%d: %s",
                document.article_id,
                _describe(error),
            )
            continue
        uploaded[file.id] = document
    if not uploaded:
        return set()

    try:
        batch = client.vector_stores.file_batches.create(
            store_id, files=[_batch_file(*item) for item in uploaded.items()]
        )
    except openai.OpenAIError as error:
        logger.error(
            "Failed to add %d files to the store: %s", len(uploaded), _describe(error)
        )
        remove_files(client, store_id, uploaded)
        return set()

    try:
        _wait_for_batch(client, store_id, batch.id)
        files = list(
            client.vector_stores.file_batches.list_files(
                batch.id, vector_store_id=store_id, limit=PAGE_SIZE
            )
        )
    except openai.OpenAIError as error:
        # Keep the files: they may still complete, and the next run will see them
        logger.error(
            "Failed to read the status of batch %s: %s", batch.id, _describe(error)
        )
        return set()

    completed: set[int] = set()
    for file in files:
        article_id = uploaded[file.id].article_id
        if file.status == COMPLETED:
            completed.add(article_id)
            continue
        reason = file.last_error.message if file.last_error else "no error given"
        logger.error("Article id=%d is %s: %s", article_id, file.status, reason)
        if file.status in DEAD_STATUSES:
            remove_files(client, store_id, [file.id])
    return completed


def _describe(error: openai.OpenAIError) -> str:
    """Return the type and status; the message can contain part of the key."""
    name = type(error).__name__
    if isinstance(error, openai.APIStatusError):
        return f"{name} status={error.status_code}"
    return name


def _batch_file(file_id: str, document: Document) -> BatchFile:
    return {
        "file_id": file_id,
        "attributes": {
            "article_id": str(document.article_id),
            "content_hash": document.content_hash,
        },
        "chunking_strategy": {
            "type": "static",
            "static": {
                "max_chunk_size_tokens": MAX_CHUNK_TOKENS,
                "chunk_overlap_tokens": CHUNK_OVERLAP_TOKENS,
            },
        },
    }


def _wait_for_batch(client: OpenAI, store_id: str, batch_id: str) -> None:
    """Wait until the batch is final or the deadline passes."""
    deadline = time.monotonic() + GROUP_DEADLINE_SECONDS
    while True:
        batch = client.vector_stores.file_batches.retrieve(
            batch_id, vector_store_id=store_id
        )
        if batch.status != "in_progress":
            return
        if time.monotonic() >= deadline:
            logger.error("Batch %s is not finished, stopped waiting", batch_id)
            return
        time.sleep(POLL_SECONDS)


def _delete_file(client: OpenAI, file_id: str) -> None:
    try:
        client.files.delete(file_id)
    except openai.NotFoundError:
        pass  # Already deleted


def _detach_file(client: OpenAI, store_id: str, file_id: str) -> None:
    try:
        client.vector_stores.files.delete(file_id, vector_store_id=store_id)
    except openai.NotFoundError:
        pass  # Already detached


def _to_remote_file(file: VectorStoreFile) -> RemoteFile:
    attributes = file.attributes or {}
    article_id = str(attributes.get("article_id", ""))
    content_hash = attributes.get("content_hash")
    return RemoteFile(
        file_id=file.id,
        article_id=int(article_id) if article_id.isdecimal() else None,
        content_hash=str(content_hash) if content_hash else None,
        status=file.status,
    )
