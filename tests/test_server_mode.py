"""Server mode (hosted, behind Easy Auth): who you are comes from X-MS-CLIENT-PRINCIPAL-ID, and every
/api request works on that user's own database. Two made-up users, A and B."""
import re
import threading
import time

import pytest

import db
import llm
import pipeline
import storage

A = "11111111-1111-4111-8111-111111111111"
B = "22222222-2222-4222-8222-222222222222"
H = {"x-local-accountant": "1"}
CSV = b"date,description,amount\n2026-09-01,MIGROS ZUERICH,-87.35\n2026-09-25,SALARY ACME AG,7450.00\n"


def who(uid, name="someone@example.test"):
    return {"x-ms-client-principal-id": uid, "x-ms-client-principal-name": name, **H}


def _start(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    import server
    db._ready.clear()
    c = TestClient(server.app)
    c.__enter__()
    end = time.monotonic() + 10
    while not storage.ready() and time.monotonic() < end:
        time.sleep(0.02)
    assert storage.ready()
    return c


@pytest.fixture
def env(tmp_path, monkeypatch, fake_llm, fake_ecb):
    monkeypatch.setenv("LOCAL_ACCOUNTANT_MODE", "server")
    monkeypatch.setenv("FINANCE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("LOCAL_ACCOUNTANT_STORAGE_DIR", str(tmp_path / "blobs"))
    monkeypatch.setenv("LOCAL_ACCOUNTANT_ALLOWED_HOSTS", "testserver")
    monkeypatch.setenv("LOCAL_ACCOUNTANT_LLM_URL", "http://ollama:11434")
    monkeypatch.setattr(llm, "list_models", lambda url: ["qwen3:14b"])
    monkeypatch.setattr(llm, "warm_up", lambda *a, **k: None)  # no AI to wake in tests
    return tmp_path


@pytest.fixture
def client(env, monkeypatch):
    c = _start(monkeypatch, env)
    yield c
    c.__exit__(None, None, None)


def _scan(client, uid, data=CSV, name="statement.csv"):
    r = client.post("/api/scan", files=[("files", (name, data, "text/csv"))], headers=who(uid))
    assert r.status_code == 200, r.text
    jid = r.json()["job_id"]
    for _ in range(400):
        j = client.get("/api/jobs/" + jid, headers=who(uid)).json()
        if j["done"]:
            return jid, j
        time.sleep(0.02)
    raise AssertionError("scan did not finish")


def test_every_api_route_needs_a_signed_in_user(client):
    from fastapi.routing import APIRoute
    import server
    routes = [(m, r.path) for r in server.app.routes if isinstance(r, APIRoute) and r.path.startswith("/api/")
              for m in (r.methods or set()) - {"HEAD"}]
    assert len(routes) > 20
    for method, path in routes:
        url = re.sub(r"\{[^}]+\}", "1", path)
        assert client.request(method, url, headers=H).status_code == 401, (method, url)
        bad = {"x-ms-client-principal-id": "../../etc", **H}  # only a well-formed object ID makes a path
        assert client.request(method, url, headers=bad).status_code == 401, (method, url)


def test_health_probe_needs_nothing(client):
    assert client.get("/healthz", headers={"host": "10.0.3.7:8765"}).json() == {"ok": True}


def test_each_user_sees_only_their_own_data(client, env):
    jid, j = _scan(client, A)
    assert j["files"][0]["status"] == "done" and j["files"][0]["added"] == 2
    a, b = who(A), who(B)
    assert client.get("/api/status", headers=a).json()["transactions"] == 2
    assert client.get("/api/status", headers=b).json()["transactions"] == 0
    assert client.get("/api/imports", headers=b).json() == []
    assert client.post("/api/search", json={"q": "MIGROS"}, headers=b).json() == []
    assert len(client.post("/api/search", json={"q": "MIGROS"}, headers=a).json()) == 1
    assert client.get("/api/report/all", headers=b).json()["years"] == []
    assert "MIGROS" not in client.get("/api/export.csv", headers=b).text
    assert client.get("/api/jobs/" + jid, headers=b).status_code == 404  # B can't follow A's scan

    # A's categories and remembered rules stay A's
    assert client.post("/api/categories", json={"name": "Only A"}, headers=a).status_code == 200
    txn = client.post("/api/search", json={"q": "MIGROS"}, headers=a).json()[0]
    cat = next(c["id"] for c in client.get("/api/categories", headers=a).json() if c["name"] == "Only A")
    client.post("/api/assign", json={"txn_ids": [txn["id"]], "category_id": cat, "remember": True,
                                     "pattern": "migros zuerich"}, headers=a)
    assert "Only A" not in [c["name"] for c in client.get("/api/categories", headers=b).json()]
    assert "migros zuerich" not in [r["pattern"] for r in client.get("/api/rules", headers=b).json()]
    assert "migros zuerich" in [r["pattern"] for r in client.get("/api/rules", headers=a).json()]

    # one file per person on disk
    assert {p.name for p in (env / "data" / "users").iterdir()} == {A, B}


def test_the_header_means_nothing_in_local_mode(data_dir, fake_llm, monkeypatch):
    monkeypatch.setenv("LOCAL_ACCOUNTANT_ALLOWED_HOSTS", "testserver")
    monkeypatch.setattr(llm, "list_models", lambda url: ["qwen3:14b"])
    from fastapi.testclient import TestClient
    import server
    with TestClient(server.app) as c:
        r = c.post("/api/scan", files=[("files", ("s.csv", CSV, "text/csv"))], headers=who(A))
        jid = r.json()["job_id"]
        for _ in range(400):
            if c.get("/api/jobs/" + jid).json()["done"]:
                break
            time.sleep(0.02)
        assert c.get("/api/status", headers=who(B)).json()["transactions"] == 2  # same local database
        assert c.get("/api/status").json()["server_mode"] is False
    assert not (data_dir / "users").exists()


def test_status_never_wakes_the_ai(client, monkeypatch):
    def must_not_call(url):
        raise AssertionError("status asked the AI")
    monkeypatch.setattr(llm, "list_models", must_not_call)
    s = client.get("/api/status", headers=who(A, "alice@example.test")).json()
    assert s["server_mode"] is True and s["llm_ok"] is True and s["user"] == "alice@example.test"


def test_notes_wake_a_sleeping_ai(client, monkeypatch):
    woken = threading.Event()

    def asleep(url):
        raise llm.LLMError("Local LLM not reachable at %s" % url, "unreachable")
    monkeypatch.setattr(llm, "list_models", asleep)
    monkeypatch.setattr(llm, "warm_up", lambda *a, **k: woken.set())
    r = client.post("/api/notes", json={"month": "2026-09"}, headers=who(A))
    assert r.status_code == 503 and "starting up" in r.json()["detail"]
    assert woken.wait(5)


def test_the_ai_is_set_by_the_server(client):
    a = who(A)
    assert client.get("/api/settings", headers=a).json()["llm_url"] == "http://ollama:11434"
    assert client.post("/api/settings", json={"llm_url": "http://127.0.0.1:11434"}, headers=a).status_code == 400
    assert client.post("/api/settings", json={"confidence_threshold": 0.9}, headers=a).status_code == 200


def test_one_scan_at_a_time_per_user(client, monkeypatch):
    go = threading.Event()
    monkeypatch.setattr(llm, "warm_up", lambda *a, **k: go.wait(10))  # the first scan waits for the AI
    first = client.post("/api/scan", files=[("files", ("a.csv", CSV, "text/csv"))], headers=who(A))
    assert first.status_code == 200
    again = client.post("/api/scan", files=[("files", ("b.csv", CSV, "text/csv"))], headers=who(A))
    assert again.status_code == 409
    go.set()
    end = time.monotonic() + 10
    while pipeline.busy(A) and time.monotonic() < end:
        time.sleep(0.02)


def test_scan_size_is_limited(client, monkeypatch):
    monkeypatch.setenv("LOCAL_ACCOUNTANT_MAX_SCAN_MB", "1")
    big = CSV + b"x" * (700 * 1024)
    files = [("files", ("a.csv", big, "text/csv")), ("files", ("b.csv", big, "text/csv"))]
    r = client.post("/api/scan", files=files, headers=who(A))
    assert r.status_code == 400 and "at most 1 MB" in r.json()["detail"]


def test_download_and_delete_my_data(client, env):
    _scan(client, A)
    a = who(A)
    assert client.get("/api/account/database", headers=a).content.startswith(b"SQLite format 3")
    assert client.post("/api/account/delete", json={"confirm": "yes"}, headers=a).status_code == 400
    sync = storage.current()
    assert sync
    sync.flush()
    assert (env / "blobs" / "users" / A / "finance.db").exists()
    assert client.post("/api/account/delete", json={"confirm": "DELETE"}, headers=a).status_code == 200
    assert not (env / "blobs" / "users" / A / "finance.db").exists()
    assert client.get("/api/status", headers=a).json()["transactions"] == 0  # a fresh, empty database


def test_data_survives_a_restart(env, monkeypatch):
    c = _start(monkeypatch, env)
    _scan(c, A)
    c.__exit__(None, None, None)  # shutdown: pending saves are flushed
    import shutil
    shutil.rmtree(env / "data")   # a new replica starts with an empty disk
    c = _start(monkeypatch, env)
    try:
        assert c.get("/api/status", headers=who(A)).json()["transactions"] == 2
    finally:
        c.__exit__(None, None, None)


def test_api_waits_until_storage_is_ready(env, monkeypatch):
    from fastapi.testclient import TestClient
    import server
    loaded = threading.Event()
    load_all = storage.Sync.load_all

    def slow_load(self):  # e.g. many databases to download
        loaded.wait(10)
        load_all(self)

    monkeypatch.setattr(storage.Sync, "load_all", slow_load)
    with TestClient(server.app) as c:
        r = c.get("/api/status", headers=who(A))
        assert r.status_code == 503 and "starting" in r.json()["detail"]
        loaded.set()
