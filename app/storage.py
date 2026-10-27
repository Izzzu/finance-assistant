"""Server mode: keeps each user's database file in Blob Storage.

A Container Apps replica has no disk that survives a restart or a deploy. So the replica works on
local copies (data/users/<id>/finance.db) and saves a whole-file copy to Blob Storage shortly after
every change; Blob versioning keeps every save. Until the databases are loaded, ready() is False
and the API answers 503.

There's no lock: the app assumes it's the only replica writing. A deploy briefly runs the old and
the new revision side by side, and a change made on the old one then can be lost. That's a
decided shortcut (docs/future-improvements.md): don't use the app while deploying.

Where the files go, the first one set wins:
  LOCAL_ACCOUNTANT_BLOB_URL                https://<account>.blob.core.windows.net/<container>,
                                           reached with the app's managed identity (no keys)
  LOCAL_ACCOUNTANT_BLOB_CONNECTION_STRING  Azurite, the local Blob emulator
                                           (container: LOCAL_ACCOUNTANT_BLOB_CONTAINER, default userdata)
  LOCAL_ACCOUNTANT_STORAGE_DIR             a plain folder, for development and tests
"""
from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

import db

if TYPE_CHECKING:
    from azure.storage.blob import ContainerClient

log = logging.getLogger("local_accountant.storage")

PREFIX = "users/"  # users/<object-id>/finance.db


class Store(Protocol):
    def names(self, prefix: str) -> list[str]: ...
    def get(self, name: str) -> bytes: ...
    def put(self, name: str, data: bytes) -> None: ...
    def delete(self, name: str) -> None: ...


class FolderStore:
    """Blobs as files in a folder. For development and tests."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, name: str) -> Path:
        p = (self.root / name).resolve()
        if self.root not in p.parents:
            raise ValueError("bad blob name %r" % name)
        return p

    def names(self, prefix: str) -> list[str]:
        out: list[str] = []
        for p in self.root.rglob("*"):
            n = p.relative_to(self.root).as_posix()
            if p.is_file() and n.startswith(prefix) and not n.endswith(".tmp"):
                out.append(n)
        return sorted(out)

    def get(self, name: str) -> bytes:
        return self._path(name).read_bytes()

    def put(self, name: str, data: bytes) -> None:
        p = self._path(name)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, p)

    def delete(self, name: str) -> None:
        self._path(name).unlink(missing_ok=True)

class AzureStore:
    """A Blob Storage container, through the Azure SDK."""

    def __init__(self, container: ContainerClient) -> None:
        self.c = container

    def names(self, prefix: str) -> list[str]:
        return [str(b.name) for b in self.c.list_blobs(name_starts_with=prefix)]

    def get(self, name: str) -> bytes:
        return self.c.download_blob(name).readall()

    def put(self, name: str, data: bytes) -> None:
        self.c.upload_blob(name, data, overwrite=True)

    def delete(self, name: str) -> None:
        from azure.core.exceptions import ResourceNotFoundError
        try:
            self.c.delete_blob(name)
        except ResourceNotFoundError:
            pass

def blob_name(path: Path) -> str:
    """data/users/<id>/finance.db -> users/<id>/finance.db"""
    return path.relative_to(db.data_dir()).as_posix()


class Sync:
    """Loads every user database at start, saves changes soon after."""

    def __init__(self, store: Store, debounce: float = 2.0, retry: float = 5.0) -> None:
        self.store = store
        self.debounce = debounce
        self.retry = retry  # seconds between attempts to load, while Blob Storage doesn't answer
        self.ready = threading.Event()
        self._stop = threading.Event()
        self._mu = threading.Lock()
        self._pending: dict[Path, float] = {}  # database -> when to save it
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="storage", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.load_all()
                break
            except Exception:
                log.exception("couldn't load the databases from Blob Storage; retrying")
                self._stop.wait(self.retry)
        if self._stop.is_set():
            return
        self.ready.set()
        while not self._stop.wait(0.25):
            self._save_due()

    def load_all(self) -> None:
        """Bring every user's saved database to the local disk, upgrade it if the app is newer, and
        clean it up, saving it again: an older copy can still hold deleted rows in unused space, or
        the AI's answers for merchants whose transactions were deleted."""
        for name in self.store.names(PREFIX):
            parts = name.split("/")
            if len(parts) != 3 or parts[2] != "finance.db":
                continue
            try:
                path = db.user_db_path(parts[1])
            except PermissionError:
                log.warning("skipping unexpected blob %s", name)
                continue
            write_local(path, self.store.get(name))
            db.forget(path)
            db.ensure(path)
            with db.db(path) as c:
                db.forget_unused_merchants(c)
            db.compact(path)
            self.save_soon(path)

    def save_soon(self, path: Path) -> None:
        if db.users_dir() not in path.parents:
            return
        with self._mu:
            self._pending.setdefault(path, time.monotonic() + self.debounce)

    def _save_due(self, everything: bool = False) -> None:
        now = time.monotonic()
        with self._mu:
            due = [p for p, t in self._pending.items() if everything or t <= now]
            for p in due:
                del self._pending[p]
        for p in due:
            if not p.exists():
                continue
            try:
                self.store.put(blob_name(p), db.snapshot(p))
            except Exception:
                log.exception("couldn't save a database to Blob Storage; retrying")
                with self._mu:
                    self._pending.setdefault(p, time.monotonic() + 5)

    def flush(self) -> None:
        self._save_due(everything=True)

    def delete(self, path: Path) -> None:
        """Remove a user's database here and in Blob Storage. Its older versions stay until the
        lifecycle rule deletes them (old_versions_days) and soft delete purges them after that."""
        with self._mu:
            self._pending.pop(path, None)
        self.store.delete(blob_name(path))
        for f in (path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")):
            f.unlink(missing_ok=True)
        db.forget(path)

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=10)
        self.flush()
        self.ready.clear()


def write_local(path: Path, data: bytes) -> None:
    """Replace a local database file with a saved copy (no connection may be open on it)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    for f in (path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")):
        f.unlink(missing_ok=True)  # leftovers would be applied to the new file
    tmp = path.with_name(path.name + ".download")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def from_env() -> Store:
    if url := os.environ.get("LOCAL_ACCOUNTANT_BLOB_URL"):
        from azure.identity import DefaultAzureCredential
        from azure.storage.blob import ContainerClient
        return AzureStore(ContainerClient.from_container_url(url, credential=DefaultAzureCredential()))
    if conn := os.environ.get("LOCAL_ACCOUNTANT_BLOB_CONNECTION_STRING"):
        from azure.core.exceptions import ResourceExistsError
        from azure.storage.blob import ContainerClient
        c = ContainerClient.from_connection_string(conn, os.environ.get("LOCAL_ACCOUNTANT_BLOB_CONTAINER", "userdata"))
        try:
            c.create_container()
        except ResourceExistsError:
            pass
        return AzureStore(c)
    if folder := os.environ.get("LOCAL_ACCOUNTANT_STORAGE_DIR"):
        return FolderStore(Path(folder))
    raise RuntimeError("Server mode needs somewhere to keep the user databases: set LOCAL_ACCOUNTANT_BLOB_URL, "
                       "LOCAL_ACCOUNTANT_BLOB_CONNECTION_STRING or LOCAL_ACCOUNTANT_STORAGE_DIR.")


_sync: Sync | None = None


def _changed(path: Path) -> None:
    if _sync:
        _sync.save_soon(path)


db.on_change(_changed)


def start(store: Store | None = None, debounce: float = 2.0) -> Sync:
    global _sync
    _sync = Sync(store or from_env(), debounce)
    _sync.start()
    return _sync


def current() -> Sync | None:
    return _sync


def ready() -> bool:
    return _sync is not None and _sync.ready.is_set()


def stop() -> None:
    global _sync
    if _sync:
        _sync.stop()
        _sync = None
