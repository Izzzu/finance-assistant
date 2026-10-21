#!/usr/bin/env python3
"""Start Local Accountant on macOS, Windows or Linux. Needs uv: https://docs.astral.sh/uv/

    uv run start.py                                   # open http://127.0.0.1:8765
    uv run start.py --port 9000 --no-browser
    uv run start.py --read statement.pdf [--redact]   # test the statement reader on one PDF/CSV
    LOCAL_ACCOUNTANT_MODE=server python start.py --host 0.0.0.0 --no-browser   # in the container

`uv run` installs the right Python and the locked dependencies (uv.lock) by itself; after that everything
runs offline. The server only listens on 127.0.0.1 (this computer). Other addresses are allowed only in
server mode, which runs behind sign-in (Easy Auth) in the container.
"""
from __future__ import annotations

import argparse
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP = ROOT / "app"


def in_project_env() -> bool:
    """True when running inside the project's uv environment (.venv)."""
    return Path(sys.prefix).resolve() == (ROOT / ".venv").resolve()


def reexec_with_uv() -> None:
    if not shutil.which("uv"):
        sys.exit("uv is required. Install it from https://docs.astral.sh/uv/getting-started/installation/\n"
                 "  macOS/Linux: curl -LsSf https://astral.sh/uv/install.sh | sh\n"
                 "  Windows:     powershell -c \"irm https://astral.sh/uv/install.ps1 | iex\"\n"
                 "then run: uv run start.py")
    sys.exit(subprocess.call(["uv", "run", "--frozen", "python", str(Path(__file__).resolve())] + sys.argv[1:],
                             cwd=str(ROOT)))


def serve(host: str, port: int, open_browser: bool) -> None:
    import uvicorn
    # technical details (errors, AI problems) go to this terminal, never to the browser
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    url = "http://127.0.0.1:%d" % port
    if open_browser:
        threading.Thread(target=lambda: (time.sleep(1.5), webbrowser.open(url)), daemon=True).start()
    where = url if host in ("127.0.0.1", "localhost", "::1") else "%s:%d (server mode)" % (host, port)
    print("\nLocal Accountant is running at %s  (Ctrl+C to stop)\n" % where)
    # one process, one worker: scan jobs live in memory, and one process writes the databases
    uvicorn.run("server:app", host=host, port=port, app_dir=str(APP), log_level="warning", workers=1)


def main() -> None:
    ap = argparse.ArgumentParser(description="Local Accountant")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1", help="only in server mode: e.g. 0.0.0.0 inside the container")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--read", metavar="FILE", help="show what the statement reader extracts from a PDF or CSV")
    ap.add_argument("--redact", action="store_true", help="with --read: mask names, merchants and amounts")
    a = ap.parse_args()
    if not in_project_env():
        return reexec_with_uv()

    if a.host not in ("127.0.0.1", "localhost", "::1") and os.environ.get("LOCAL_ACCOUNTANT_MODE") != "server":
        sys.exit("Local mode has no sign-in, so it only listens on this computer (127.0.0.1).")
    sys.path.insert(0, str(APP))
    if a.read:
        import read_pdf
        return sys.exit(read_pdf.run(str(Path(a.read).expanduser().resolve()), a.redact))
    serve(a.host, a.port, not a.no_browser)


if __name__ == "__main__":
    main()
