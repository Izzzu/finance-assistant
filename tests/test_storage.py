"""Server mode storage: per-user databases saved to Blob Storage.

Runs against FolderStore (a folder that behaves like a Blob container). The same tests run against
Azurite, the local Blob emulator, when AZURITE_CONNECTION_STRING is set (docker compose up azurite).
"""
import os
import sqlite3
import time

import pytest

import db
import llm
import storage

A = "11111111-1111-4111-8111-111111111111"


def _wait(cond, seconds=5.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture(params=["folder", "azurite"])
def store(request, tmp_path, monkeypatch):
    monkeypatch.setenv("FINANCE_DATA_DIR", str(tmp_path / "data"))
    db._ready.clear()
    if request.param == "folder":
        yield storage.FolderStore(tmp_path / "blobs")
        return
    conn = os.environ.get("AZURITE_CONNECTION_STRING")
    if not conn:
        pytest.skip("set AZURITE_CONNECTION_STRING to run against Azurite")
    from azure.storage.blob import ContainerClient
    c = ContainerClient.from_connection_string(conn, "test-%d" % time.time_ns())
    c.create_container()
    yield storage.AzureStore(c)
    c.delete_container()


@pytest.fixture
def sync(store):
    s = storage.Sync(store, debounce=0.05, retry=0.05)
    s.start()
    assert _wait(s.ready.is_set)
    yield s
    s.stop()


def test_a_change_is_saved_soon(sync, store, monkeypatch):
    monkeypatch.setattr(storage, "_sync", sync)
    path = db.ensure(db.user_db_path(A))  # a new user's database is created (and changed)
    assert _wait(lambda: "users/%s/finance.db" % A in store.names("users/"))
    saved = store.get("users/%s/finance.db" % A)
    assert saved.startswith(b"SQLite format 3")
    with db.db(path) as c:
        c.execute("INSERT INTO rules(pattern, category_id) VALUES('kafi', 1)")
    assert _wait(lambda: b"kafi" in store.get("users/%s/finance.db" % A))


def _with_deleted_row(path):
    """A database whose deleted row is still in the file, as SQLite leaves it without secure_delete."""
    c = sqlite3.connect(path)
    c.executescript("CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT); CREATE TABLE scratch(x TEXT);")
    c.execute("INSERT INTO scratch VALUES(?)", ("MIGROS-SECRET-" + "x" * 5000,))
    c.commit()
    c.execute("DELETE FROM scratch")
    c.commit()
    c.close()
    assert b"MIGROS-SECRET" in path.read_bytes()


def test_deleting_overwrites_the_row(tmp_path):
    _with_deleted_row(tmp_path / "plain.db")  # without secure_delete the text stays (checked inside)
    path = tmp_path / "app.db"
    c = db.connect(path)
    c.execute("CREATE TABLE t(x TEXT)")
    c.execute("INSERT INTO t VALUES(?)", ("MIGROS-SECRET-" + "x" * 5000,))
    c.commit()
    c.execute("DELETE FROM t")
    c.commit()
    c.close()
    assert b"MIGROS-SECRET" not in path.read_bytes()


def test_a_saved_copy_with_deleted_rows_is_compacted_and_saved_again(store, tmp_path):
    src = tmp_path / "old.db"
    _with_deleted_row(src)
    name = "users/%s/finance.db" % A
    store.put(name, src.read_bytes())
    s = storage.Sync(store, debounce=0.05, retry=0.05)
    s.start()
    try:
        assert _wait(s.ready.is_set)
        assert b"MIGROS-SECRET" not in db.user_db_path(A).read_bytes()
        assert _wait(lambda: b"MIGROS-SECRET" not in store.get(name))
    finally:
        s.stop()


def test_merchants_without_transactions_are_forgotten_on_start(store, tmp_path):
    db.data_dir().mkdir(parents=True, exist_ok=True)
    src = db.ensure(tmp_path / "old.db")  # files deleted before the cleanup existed left the AI's answers
    with db.db(src) as c:
        c.execute("INSERT INTO transactions(date, description, amount, currency, merchant_key, hash) "
                  "VALUES('2026-09-03', 'KAFI ZURICH', -5.0, 'CHF', 'kafi', 'h1')")
        c.executemany("INSERT INTO llm_cache(key, merchant, category_id, confidence) VALUES(?, ?, 1, 0.9)",
                      [("kafi|out", "Kafi"), ("gone|out", "GONE-MERCHANT")])
    name = "users/%s/finance.db" % A
    store.put(name, db.snapshot(src))
    s = storage.Sync(store, debounce=0.05, retry=0.05)
    s.start()
    try:
        assert _wait(s.ready.is_set)
        with db.db(db.user_db_path(A)) as c:
            assert [r[0] for r in c.execute("SELECT key FROM llm_cache")] == ["kafi|out"]  # still has a transaction
        assert _wait(lambda: b"GONE-MERCHANT" not in store.get(name))
    finally:
        s.stop()


def test_saved_databases_come_back_on_start(store, tmp_path):
    src = tmp_path / "old.db"
    with sqlite3.connect(src) as c:  # an older database without the app's newer columns and rows
        c.executescript("CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT);"
                        "INSERT INTO settings VALUES('currency', 'EUR');")
    store.put("users/%s/finance.db" % A, src.read_bytes())
    store.put("users/not-a-user/finance.db", b"ignored")  # only well-formed object IDs become paths
    s = storage.Sync(store, debounce=0.05, retry=0.05)
    s.start()
    try:
        assert _wait(s.ready.is_set)
        with db.db(db.user_db_path(A)) as c:
            assert db.get_settings(c)["currency"] == "EUR"                       # the user's data
            assert c.execute("SELECT COUNT(*) FROM categories").fetchone()[0] > 0  # upgraded on load
        assert not (db.users_dir() / "not-a-user").exists()
    finally:
        s.stop()


def test_start_retries_until_blob_storage_answers(store, monkeypatch):
    calls = []
    names = store.names

    def flaky(prefix):
        calls.append(prefix)
        if len(calls) == 1:
            raise OSError("Blob Storage not reachable")
        return names(prefix)

    monkeypatch.setattr(store, "names", flaky)
    s = storage.Sync(store, debounce=0.05, retry=0.05)
    s.start()
    try:
        assert _wait(s.ready.is_set) and len(calls) == 2  # a blip at start-up doesn't leave it "starting"
    finally:
        s.stop()


def test_delete_removes_the_saved_copy(sync, store, monkeypatch):
    monkeypatch.setattr(storage, "_sync", sync)
    path = db.ensure(db.user_db_path(A))
    assert _wait(lambda: store.names("users/"))
    sync.delete(path)
    assert not path.exists() and store.names("users/") == []


# ------------------------------------------------------------------ waking an AI that scaled to zero

def test_warm_up_waits_until_the_ai_answers(monkeypatch):
    tries, posts = [], []

    def models(url):
        tries.append(url)
        if len(tries) < 3:
            raise llm.LLMError("not reachable yet", "unreachable")
        return ["qwen3:14b"]

    monkeypatch.setattr(llm, "list_models", models)
    monkeypatch.setattr(llm, "_post", lambda url, path, body, timeout: posts.append((path, body)) or {})
    llm.warm_up({"llm_url": "http://ollama"}, "qwen3:14b", 60, sleep=lambda s: None)
    assert len(tries) == 3 and posts == [("/api/generate", {"model": "qwen3:14b", "prompt": "", "keep_alive": "30m",
                                                            "options": {"num_ctx": llm.SERVER_NUM_CTX}})]


@pytest.mark.parametrize("options", [None, {"num_ctx": 4096}, {"num_ctx": 16384, "num_predict": 6000}])
def test_server_mode_loads_the_model_once(monkeypatch, options):
    """Ollama reloads the model when num_ctx changes, so in server mode every request uses the same one."""
    monkeypatch.setenv("LOCAL_ACCOUNTANT_MODE", "server")
    sent = []
    monkeypatch.setattr(llm, "_post", lambda url, path, body, timeout: sent.append(body) or {"message": {}})
    llm.chat({"llm_url": "http://ollama", "llm_model": "qwen3:14b"}, [], options=options)
    assert sent[0]["options"]["num_ctx"] == llm.SERVER_NUM_CTX


def test_warm_up_gives_up_with_a_plain_message(monkeypatch):
    def down(url):
        raise llm.LLMError("Local LLM not reachable at http://ollama", "unreachable")
    monkeypatch.setattr(llm, "list_models", down)
    with pytest.raises(llm.LLMError) as e:
        llm.warm_up({"llm_url": "http://ollama"}, "qwen3:14b", 0, sleep=lambda s: None)
    assert e.value.kind == "starting" and "try again" in e.value.user_message
