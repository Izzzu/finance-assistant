"""Server mode: keeps each user's database file in Blob Storage.

A Container Apps replica has no disk that survives a restart or a deploy. So the replica works on
local copies (data/users/<id>/finance.db) and saves a whole-file copy to Blob Storage shortly after
every change; Blob versioning keeps every save. A lease on a lock blob makes sure only one replica
writes at a time, e.g. while a deploy briefly runs the old and the new revision side by side.
Until this replica holds the lease and has loaded the databases, ready() is False and the API
answers 503.

Where the files go, the first one set wins:
  LOCAL_ACCOUNTANT_BLOB_URL                https://<account>.blob.core.windows.net/<container>,
                                           reached with the app's managed identity (no keys)
  LOCAL_ACCOUNTANT_BLOB_CONNECTION_STRING  Azurite, the local Blob emulator
                                           (container: LOCAL_ACCOUNTANT_BLOB_CONTAINER, default userdata)
  LOCAL_ACCOUNTANT_STORAGE_DIR             a plain folder, for development and tests
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

import db

if TYPE_CHECKING:
    from azure.storage.blob import ContainerClient

log = logging.getLogger("local_accountant.storage")

LOCK = "lock"      # the blob whose lease marks the one replica allowed to write
PREFIX = "users/"  # users/<object-id>/finance.db


class Store(Protocol):
    def names(self, prefix: str) -> list[str]: ...
    def get(self, name: str) -> bytes: ...
    def put(self, name: str, data: bytes) -> None: ...
    def delete(self, name: str) -> None: ...
    def acquire(self, name: str, seconds: int) -> str | None:
        """A new lease id, or None while someone else holds the lease."""
        ...
    def renew(self, name: str, lease: str) -> bool: ...
    def release(self, name: str, lease: str) -> None: ...


class FolderStore:
    """Blobs as files in a folder, leases as small JSON files next to them. For development and tests."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self._mu = threading.Lock()

    def _path(self, name: str) -> Path:
        p = (self.root / name).resolve()
        if self.root not in p.parents:
            raise ValueError("bad blob name %r" % name)
        return p

    def names(self, prefix: str) -> list[str]:
        out: list[str] = []
        for p in self.root.rglob("*"):
            n = p.relative_to(self.root).as_posix()
            if p.is_file() and n.startswith(prefix) and not n.endswith((".lease", ".tmp")):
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

    def _lease(self, name: str) -> tuple[Path, dict[str, object] | None]:
        f = self._path(name + ".lease")
        try:
            cur: dict[str, object] = json.loads(f.read_text())
        except (OSError, ValueError):
            return f, None
        return f, cur

    def acquire(self, name: str, seconds: int) -> str | None:
        with self._mu:
            f, cur = self._lease(name)
            if cur and float(str(cur["until"])) > time.time():
                return None
            lease = uuid.uuid4().hex
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps({"id": lease, "seconds": seconds, "until": time.time() + seconds}))
            return lease

    def renew(self, name: str, lease: str) -> bool:
        with self._mu:
            f, cur = self._lease(name)
            if not cur or cur["id"] != lease:
                return False
            cur["until"] = time.time() + float(str(cur["seconds"]))
            f.write_text(json.dumps(cur))
            return True

    def release(self, name: str, lease: str) -> None:
        with self._mu:
            f, cur = self._lease(name)
            if cur and cur["id"] == lease:
                f.unlink(missing_ok=True)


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

    def acquire(self, name: str, seconds: int) -> str | None:
        from azure.core.exceptions import HttpResponseError
        blob = self.c.get_blob_client(name)
        try:
            blob.upload_blob(b"", overwrite=False)  # the lock blob must exist before it can be leased
        except HttpResponseError as e:
            if e.status_code not in (409, 412):  # already there (and maybe leased)
                raise
        try:
            return blob.acquire_lease(lease_duration=seconds).id
        except HttpResponseError as e:
            if e.status_code == 409:  # another replica holds it
                return None
            raise

    def renew(self, name: str, lease: str) -> bool:
        from azure.core.exceptions import HttpResponseError
        from azure.storage.blob import BlobLeaseClient
        try:
            BlobLeaseClient(self.c.get_blob_client(name), lease_id=lease).renew()
            return True
        except HttpResponseError:
            return False

    def release(self, name: str, lease: str) -> None:
        from azure.core.exceptions import HttpResponseError
        from azure.storage.blob import BlobLeaseClient
        try:
            BlobLeaseClient(self.c.get_blob_client(name), lease_id=lease).release()
        except HttpResponseError:
            pass


def blob_name(path: Path) -> str:
    """data/users/<id>/finance.db -> users/<id>/finance.db"""
    return path.relative_to(db.data_dir()).as_posix()


class Sync:
    """Single writer: holds the lease, loads every user database at start, saves changes soon after."""

    def __init__(self, store: Store, debounce: float = 2.0, lease_seconds: int = 60, retry: float = 5.0) -> None:
        if not 15 <= lease_seconds <= 60:
            raise ValueError("Blob Storage leases last 15 to 60 seconds")
        self.store = store
        self.debounce = debounce
        self.lease_seconds = lease_seconds
        self.retry = retry  # seconds between attempts to get the lease
        self.lease: str | None = None
        self.ready = threading.Event()
        self._stop = threading.Event()
        self._mu = threading.Lock()
        self._pending: dict[Path, float] = {}  # database -> when to save it
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="storage", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set() and not self.lease:
            try:
                self.lease = self.store.acquire(LOCK, self.lease_seconds)
            except Exception:
                log.exception("couldn't get the storage lease; retrying")
            if not self.lease:
                log.warning("another replica holds the storage lease; waiting for it")
                self._stop.wait(self.retry)
        if self._stop.is_set():
            return
        self.load_all()
        self.ready.set()
        renewed = next_renew = time.monotonic()
        while not self._stop.wait(0.25):
            now = time.monotonic()
            if now >= next_renew:
                try:
                    ok = self.store.renew(LOCK, self.lease or "")
                except Exception:
                    log.exception("couldn't renew the storage lease; retrying")
                    ok = None
                if ok:
                    renewed, next_renew = now, now + self.lease_seconds / 3
                elif ok is False or now - renewed > self.lease_seconds:
                    log.error("lost the storage lease (another replica took over); this replica stops writing")
                    self.ready.clear()
                    self.lease = None
                    return
                else:
                    next_renew = now + 5
            self._save_due()

    def load_all(self) -> None:
        """Bring every user's saved database to the local disk and upgrade it if the app is newer."""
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
            if not self.lease or not p.exists():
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
        """Remove a user's database here and in Blob Storage (versions stay until soft delete purges them)."""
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
        if self.lease:
            self.flush()
            self.store.release(LOCK, self.lease)
            self.lease = None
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


def start(store: Store | None = None, debounce: float = 2.0, lease_seconds: int = 60) -> Sync:
    global _sync
    _sync = Sync(store or from_env(), debounce, lease_seconds)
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
