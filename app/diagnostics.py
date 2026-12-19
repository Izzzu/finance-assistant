"""Opt-in diagnostics, for measuring the local AI from outside the app (e.g. the model evaluation).

Off unless LOCAL_ACCOUNTANT_DIAGNOSTICS_DIR is set, and never in server mode. When on, the app writes:
  requests.jsonl       one line per AI request: what it was for (reading a file, categorizing), the model,
                       the context size, and Ollama's token and time counters, or the error
  reader/<file>.json   what the statement reader showed the AI and its raw answer, per scanned PDF

These files hold the full text of the statements read. They stay on this computer: keep them private.
"""
from __future__ import annotations

import json
import os
import threading
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any

import db

ENV = "LOCAL_ACCOUNTANT_DIAGNOSTICS_DIR"

_task: ContextVar[dict[str, str]] = ContextVar("diagnostics_task", default={})
_lock = threading.Lock()


def folder() -> Path | None:
    """Where diagnostics go, or None when they're off."""
    d = os.environ.get(ENV, "").strip()
    return Path(d) if d and not db.server_mode() else None


@contextmanager
def task(name: str, file: str | None = None) -> Generator[None, None, None]:
    """Label the AI requests made inside: 'reading' (with the file's name) or 'categorizing'."""
    token = _task.set({"task": name, "file": file} if file else {"task": name})
    try:
        yield
    finally:
        _task.reset(token)


def request(record: dict[str, Any]) -> None:
    """Append one AI request to requests.jsonl, with the current task's label."""
    d = folder()
    if d is None:
        return
    line = json.dumps({**_task.get(), **record}, ensure_ascii=False)
    with _lock:
        d.mkdir(parents=True, exist_ok=True)
        with (d / "requests.jsonl").open("a", encoding="utf-8") as f:
            f.write(line + "\n")


def reader_trace(file: str, trace: Sequence[object]) -> None:
    """Save what the statement reader showed the AI for one file, and its raw answer."""
    d = folder()
    if d is None:
        return
    out = d / "reader"
    out.mkdir(parents=True, exist_ok=True)
    (out / (os.path.basename(file) + ".json")).write_text(
        json.dumps({"file": file, "trace": list(trace)}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
