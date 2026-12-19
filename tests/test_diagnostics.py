"""Opt-in diagnostics (LOCAL_ACCOUNTANT_DIAGNOSTICS_DIR) and the fixed context size (LOCAL_ACCOUNTANT_SERVER_CONTEXT)."""
import json

import pytest

import statements

OLLAMA_ANSWER = {"message": {"content": "ok"}, "done_reason": "stop", "prompt_eval_count": 120,
                 "prompt_eval_duration": 2_000_000_000, "eval_count": 30, "eval_duration": 1_500_000_000}


@pytest.fixture
def ollama(monkeypatch):
    """Stands in for Ollama's /api/chat; keeps the request bodies."""
    import llm
    bodies = []

    def post(url, path, body, timeout):
        bodies.append(body)
        return OLLAMA_ANSWER

    monkeypatch.setattr(llm, "_post", post)
    return bodies


SETTINGS = {"llm_url": "http://127.0.0.1:11434", "llm_model": "m"}


def test_off_by_default(tmp_path, monkeypatch, ollama):
    import diagnostics
    import llm
    monkeypatch.delenv(diagnostics.ENV, raising=False)
    assert diagnostics.folder() is None
    llm.chat(SETTINGS, [{"role": "user", "content": "hi"}])
    assert list(tmp_path.iterdir()) == []


def test_requests_are_logged_with_their_task(tmp_path, monkeypatch, ollama):
    import diagnostics
    import llm
    monkeypatch.setenv(diagnostics.ENV, str(tmp_path))
    with diagnostics.task("reading", "a.pdf"):
        llm.chat(SETTINGS, [{"role": "user", "content": "hi"}])
    with diagnostics.task("categorizing"):
        llm.chat(SETTINGS, [{"role": "user", "content": "hi"}])
    lines = [json.loads(x) for x in (tmp_path / "requests.jsonl").read_text().splitlines()]
    assert [(x["task"], x.get("file")) for x in lines] == [("reading", "a.pdf"), ("categorizing", None)]
    first = lines[0]
    assert first["model"] == "m" and first["num_ctx"] == 8192 and first["cut_off"] is False
    assert (first["prompt_tokens"], first["prompt_seconds"], first["tokens"], first["token_seconds"]) == (120, 2.0, 30, 1.5)


def test_failed_request_is_logged(tmp_path, monkeypatch):
    import diagnostics
    import llm

    def post(url, path, body, timeout):
        raise llm.LLMError("Local LLM not reachable (timed out)", "unreachable")

    monkeypatch.setattr(llm, "_post", post)
    monkeypatch.setenv(diagnostics.ENV, str(tmp_path))
    with pytest.raises(llm.LLMError):
        llm.chat(SETTINGS, [{"role": "user", "content": "hi"}])
    line = json.loads((tmp_path / "requests.jsonl").read_text())
    assert line["error"] == "unreachable" and line["timed_out"] is True


def test_reader_trace_is_saved_for_each_pdf(tmp_path, monkeypatch, conn):
    import db
    import diagnostics
    import pipeline
    out = tmp_path / "diagnostics"
    monkeypatch.setenv(diagnostics.ENV, str(out))
    pipeline.ingest(conn, "pf.pdf", statements.postfinance()[0], db.get_settings(conn))
    saved = json.loads((out / "reader" / "pf.pdf.json").read_text())
    assert saved["file"] == "pf.pdf"
    [page] = saved["trace"]
    assert page["content"] and json.loads(page["answer"])["transactions"] and page["error"] is None


def test_never_in_server_mode(tmp_path, monkeypatch):
    import diagnostics
    monkeypatch.setenv(diagnostics.ENV, str(tmp_path))
    monkeypatch.setenv("LOCAL_ACCOUNTANT_MODE", "server")
    assert diagnostics.folder() is None


@pytest.mark.parametrize("value,num_ctx", [(None, 8192), ("1", 16384)])
def test_server_context_on_request(monkeypatch, ollama, value, num_ctx):
    import llm
    if value is None:
        monkeypatch.delenv("LOCAL_ACCOUNTANT_SERVER_CONTEXT", raising=False)
    else:
        monkeypatch.setenv("LOCAL_ACCOUNTANT_SERVER_CONTEXT", value)
    llm.chat(SETTINGS, [{"role": "user", "content": "hi"}])
    assert ollama[0]["options"]["num_ctx"] == num_ctx == (llm.SERVER_NUM_CTX if value else 8192)
