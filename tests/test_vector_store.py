"""Tests for src/vector_store.py, using the real SDK with an in-memory API."""

import json
import re
from typing import Any

import httpx2
import pytest
from openai import OpenAI

from src import vector_store
from src.state import RemoteFile, compute_delta
from src.vector_store import Document, SyncResult

STORE = "store-1"


class FakeApi:
    """The parts of the OpenAI API that the job uses."""

    def __init__(self) -> None:
        self.stores: list[dict[str, Any]] = []  # Oldest first
        self.files: dict[str, str] = {}  # File id -> file name
        self.entries: dict[str, dict[str, Any]] = {}  # Store files, oldest first
        self.batches: dict[str, list[str]] = {}
        self.batch_requests: list[dict[str, Any]] = []
        self.deletions: list[str] = []
        self.statuses: dict[str, str] = {}  # Article id -> status after an upload
        self.rejected_paths: set[str] = set()  # "METHOD /path" that fails
        self.rejection = (400, "rejected")  # Status and message
        self.created = 0

    def add_entry(
        self,
        file_id: str,
        article_id: int = 1,
        content_hash: str = "old",
        status: str = "completed",
    ) -> None:
        self.files[file_id] = f"{file_id}.md"
        attributes = {"article_id": str(article_id), "content_hash": content_hash}
        self._attach(file_id, attributes, status)

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        path = request.url.path.removeprefix("/v1")
        route = f"{request.method} {path}"
        if route in self.rejected_paths:
            status, message = self.rejection
            return httpx2.Response(status, json={"error": {"message": message}})
        if route == "GET /vector_stores":
            return self._page(self.stores, request)
        if route == "POST /vector_stores":
            store = self.make_store(json.loads(request.content)["name"])
            return httpx2.Response(200, json=store)
        if route == "POST /files":
            name = re.search(rb'filename="([^"]+)"', request.content)
            assert name
            file_id = self._new_id("file")
            self.files[file_id] = name[1].decode()
            return httpx2.Response(200, json={"id": file_id, "object": "file"})
        if route == f"POST /vector_stores/{STORE}/file_batches":
            return self._create_batch(json.loads(request.content))
        if match := re.fullmatch(rf"GET /vector_stores/{STORE}/file_batches/([^/]+)", route):
            return self._batch(match[1])
        if match := re.fullmatch(
            rf"GET /vector_stores/{STORE}/file_batches/([^/]+)/files", route
        ):
            entries = [self.entries[file_id] for file_id in self.batches[match[1]]]
            return self._page(entries, request)
        if route == f"GET /vector_stores/{STORE}/files":
            return self._page(list(reversed(self.entries.values())), request)
        if match := re.fullmatch(r"DELETE /files/(.+)", route):
            return self._delete("file", self.files, match[1])
        if match := re.fullmatch(rf"DELETE /vector_stores/{STORE}/files/(.+)", route):
            return self._delete("entry", self.entries, match[1])
        raise AssertionError(f"Unexpected request: {route}")

    def make_store(self, name: str) -> dict[str, Any]:
        store = {"id": self._new_id("store"), "object": "vector_store", "name": name}
        self.stores.append(store)
        return store

    def _new_id(self, prefix: str) -> str:
        self.created += 1
        return f"{prefix}-{self.created}"

    def _attach(self, file_id: str, attributes: dict[str, str], status: str) -> None:
        error = {"code": "server_error", "message": "bad file"}
        self.entries[file_id] = {
            "id": file_id,
            "object": "vector_store.file",
            "status": status,
            "attributes": attributes,
            "last_error": error if status == "failed" else None,
        }

    def _create_batch(self, body: dict[str, Any]) -> httpx2.Response:
        self.batch_requests.append(body)
        batch_id = self._new_id("batch")
        self.batches[batch_id] = [file["file_id"] for file in body["files"]]
        for file in body["files"]:
            status = self.statuses.get(file["attributes"]["article_id"], "completed")
            self._attach(file["file_id"], file["attributes"], status)
        return self._batch(batch_id)

    def _batch(self, batch_id: str) -> httpx2.Response:
        statuses = [self.entries[i]["status"] for i in self.batches[batch_id]]
        status = "in_progress" if "in_progress" in statuses else "completed"
        return httpx2.Response(200, json={"id": batch_id, "status": status})

    def _delete(self, kind: str, items: dict[str, Any], item_id: str) -> httpx2.Response:
        self.deletions.append(f"{kind} {item_id}")
        if item_id not in items:
            return httpx2.Response(404, json={"error": {"message": "not found"}})
        del items[item_id]
        return httpx2.Response(200, json={"id": item_id, "deleted": True})

    @staticmethod
    def _page(items: list[dict[str, Any]], request: httpx2.Request) -> httpx2.Response:
        ids = [item["id"] for item in items]
        after = request.url.params.get("after")
        start = ids.index(after) + 1 if after else 0
        end = start + int(request.url.params["limit"])
        data = items[start:end]
        page = {"object": "list", "data": data, "has_more": end < len(items)}
        if data:
            page |= {"first_id": data[0]["id"], "last_id": data[-1]["id"]}
        return httpx2.Response(200, json=page)


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> FakeApi:
    monkeypatch.setattr(vector_store, "POLL_SECONDS", 0)
    return FakeApi()


@pytest.fixture
def client(api: FakeApi) -> OpenAI:
    http_client = httpx2.Client(transport=httpx2.MockTransport(api.handle))
    return OpenAI(api_key="test-key", http_client=http_client, max_retries=0)


def run(client: OpenAI, *article_ids: int) -> SyncResult:
    """Sync articles whose current hash is "new"."""
    documents = {
        i: Document(i, f"{i}-Title", f"# Article {i}\n", "new") for i in article_ids
    }
    remote = vector_store.list_files(client, STORE)
    delta = compute_delta({i: "new" for i in article_ids}, remote)
    return vector_store.sync(client, STORE, documents, delta)


def test_finds_the_store_on_a_later_page(
    api: FakeApi, client: OpenAI, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(vector_store, "PAGE_SIZE", 2)
    for name in ("a", "b", "magpie-old", "magpie", "magpie"):
        api.make_store(name)

    assert vector_store.find_or_create_store(client, "magpie") == api.stores[3]["id"]
    assert len(api.stores) == 5


def test_creates_the_store_when_it_is_missing(api: FakeApi, client: OpenAI) -> None:
    store_id = vector_store.find_or_create_store(client, "magpie")

    assert [(s["id"], s["name"]) for s in api.stores] == [(store_id, "magpie")]


def test_lists_files_from_every_page(
    api: FakeApi, client: OpenAI, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(vector_store, "PAGE_SIZE", 2)
    for number in range(1, 6):
        api.add_entry(f"f{number}", article_id=number, content_hash=f"h{number}")

    assert vector_store.list_files(client, STORE) == [
        RemoteFile(f"f{n}", n, f"h{n}", "completed") for n in (5, 4, 3, 2, 1)
    ]


def test_foreign_file_has_no_article_id(api: FakeApi, client: OpenAI) -> None:
    api.add_entry("foreign")
    api.entries["foreign"]["attributes"] = {}

    assert vector_store.list_files(client, STORE) == [
        RemoteFile("foreign", None, None, "completed")
    ]


def test_upload_sends_attributes_and_chunking(api: FakeApi, client: OpenAI) -> None:
    result = run(client, 7)

    assert result == SyncResult(completed=[7], failed=[])
    assert list(api.files.values()) == ["7-Title.md"]
    [file] = api.batch_requests[0]["files"]
    assert file["attributes"] == {"article_id": "7", "content_hash": "new"}
    assert file["chunking_strategy"] == {
        "type": "static",
        "static": {"max_chunk_size_tokens": 2400, "chunk_overlap_tokens": 300},
    }


def test_second_run_uploads_nothing(
    api: FakeApi, client: OpenAI, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(vector_store, "GROUP_SIZE", 2)
    assert run(client, 1, 2, 3).completed == [1, 2, 3]
    assert len(api.batch_requests) == 2

    assert run(client, 1, 2, 3) == SyncResult()
    assert len(api.files) == 3


def test_old_version_is_removed_after_the_new_one_completes(
    api: FakeApi, client: OpenAI
) -> None:
    api.add_entry("old")

    assert run(client, 1).completed == [1]
    # The File goes first, so that a crash in between leaves the entry to find it by
    assert api.deletions == ["file old", "entry old"]
    assert [e["attributes"]["content_hash"] for e in api.entries.values()] == ["new"]
    assert len(api.files) == 1


@pytest.mark.parametrize("status", ["failed", "cancelled"])
def test_failed_upload_is_removed_and_the_old_version_stays(
    api: FakeApi, client: OpenAI, status: str
) -> None:
    api.add_entry("old")
    api.statuses["1"] = status

    assert run(client, 1, 2) == SyncResult(completed=[2], failed=[1])
    kept = [e["attributes"] for e in api.entries.values() if e["status"] == "completed"]
    assert {"article_id": "1", "content_hash": "old"} in kept
    assert len(api.entries) == len(api.files) == 2


def test_article_that_always_fails_leaves_no_files(api: FakeApi, client: OpenAI) -> None:
    api.statuses["1"] = "failed"

    assert run(client, 1).failed == [1]
    assert run(client, 1).failed == [1]
    assert api.files == {}
    assert api.entries == {}


def test_dead_files_from_an_earlier_run_are_removed(api: FakeApi, client: OpenAI) -> None:
    api.add_entry("good", content_hash="new")
    api.add_entry("bad", content_hash="new", status="failed")

    assert run(client, 1) == SyncResult()
    assert list(api.files) == list(api.entries) == ["good"]


def test_timed_out_upload_fails_but_keeps_both_files(
    api: FakeApi, client: OpenAI, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(vector_store, "GROUP_DEADLINE_SECONDS", 0)
    api.add_entry("old")
    api.statuses["1"] = "in_progress"

    assert run(client, 1).failed == [1]
    assert [e["status"] for e in api.entries.values()] == ["completed", "in_progress"]
    assert api.deletions == []


def test_rejected_batch_leaves_no_unattached_files(api: FakeApi, client: OpenAI) -> None:
    api.add_entry("old")
    api.rejected_paths.add(f"POST /vector_stores/{STORE}/file_batches")

    assert run(client, 1).failed == [1]
    assert list(api.files) == ["old"]


def test_file_that_is_already_deleted_is_still_detached(
    api: FakeApi, client: OpenAI
) -> None:
    api.add_entry("old")
    del api.files["old"]

    vector_store.remove_files(client, STORE, ["old"])

    assert api.entries == {}


def test_failed_removal_keeps_the_entry_for_the_next_run(
    api: FakeApi, client: OpenAI
) -> None:
    api.add_entry("old")
    api.rejected_paths.add("DELETE /files/old")

    assert run(client, 1).completed == [1]
    assert "old" in api.entries

    api.rejected_paths.clear()
    assert run(client, 1) == SyncResult()
    assert "old" not in api.entries
    assert "old" not in api.files


@pytest.mark.parametrize(
    "route",
    [
        "POST /files",
        f"POST /vector_stores/{STORE}/file_batches",
        f"GET /vector_stores/{STORE}/file_batches/batch-2",
        "DELETE /files/old",
    ],
)
def test_key_rejected_during_the_sync_is_not_logged(
    api: FakeApi, client: OpenAI, caplog: pytest.LogCaptureFixture, route: str
) -> None:
    api.add_entry("old")
    api.rejection = (401, "Incorrect API key provided: sk-proj-****abcd")
    api.rejected_paths.add(route)

    run(client, 1)

    assert "AuthenticationError status=401" in caplog.text
    assert "abcd" not in caplog.text


@pytest.mark.parametrize(
    ("tokens", "chunks"), [(1, 1), (2400, 1), (2401, 2), (4500, 2), (4501, 3)]
)
def test_estimate_chunks(tokens: int, chunks: int) -> None:
    assert vector_store.estimate_chunks("x" * tokens * 4) == chunks
