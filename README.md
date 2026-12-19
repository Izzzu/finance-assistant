# Local Accountant

A private personal-finance assistant. Upload your bank statements and get monthly and
yearly reports of where your money went. An AI that runs **on your own computer**
(Ollama) reads and categorizes the transactions. Your data never leaves the machine.

## What it does

- Reads PDF statements from any bank or card issuer, and CSV exports. Each file is
  checked against the statement's own balances: ✅ or ⚠️.
- Categorizes spending with your remembered rules first, then the local AI. Anything
  unclear is marked **To review** for you to confirm.
- Remembers your answers, so the same merchant isn't asked about twice.
- Shows monthly and yearly reports with savings rate, answers questions about your spending,
  and exports everything to CSV.

## Run it locally

You need [uv](https://docs.astral.sh/uv/) and [Ollama](https://ollama.com), plus about
10 GB of free RAM and 10 GB of disk, almost all of it for the AI model. Pull the default model once:

```bash
ollama pull qwen3:14b
```

Then start the app:

```bash
uv run start.py
```

The first run installs the dependencies (about 115 MB). The app then opens at
<http://127.0.0.1:8765>.

## How to use it

1. **Upload** your PDF or CSV statements. To try it first, use the made-up statements in
   [`sample/`](sample).
2. Click **Scan**. Each file is read, checked (✅/⚠️) and categorized.
3. **Review** the items under *To review*. Keep *remember* ticked to teach the app.
4. **Read your reports** under Month / Year / All time. Change any category inline, or
   fix a misread row with ✎.

## Configuration

These are set in **Settings** in the app:

| Setting | Default | Notes |
|---|---|---|
| LLM URL | `http://127.0.0.1:11434` | Must be local. Non-local hosts are refused. |
| Model for categories & notes | `qwen3:14b` | Any model you have in Ollama |
| Model for reading statements | `qwen3:14b` | Turns each statement page into transactions. Tens of seconds per page; larger models are slower. |
| Confidence threshold | `0.8` | Below this, a transaction is marked To review |
| Double-check AI answers | on | Asks the model twice; disagreement → To review. About 2× slower on first scans. |
| Main currency | `CHF` | |
| Exchange-rate download | on | ECB public rates. When off, manual rates are used. |

Environment variables (optional):

| Variable | Default | Notes |
|---|---|---|
| `FINANCE_DATA_DIR` | `./data` | Where the database and the cached ECB file live |
| `LOCAL_ACCOUNTANT_LLM_HOSTS` | (empty) | Comma-separated extra LLM hosts for server mode, e.g. `ollama`. Only private IPs or single-label names are accepted. |
| `LOCAL_ACCOUNTANT_ALLOWED_HOSTS` | (empty) | Comma-separated extra `Host` header values the web server accepts (server mode) |
| `LOCAL_ACCOUNTANT_SERVER_CONTEXT` | (empty) | `1`: every AI request uses the hosted app's context size (16k), so the model loads once, as in server mode. For measuring the AI locally |
| `FEATURE_FLAG_MULTIMODAL` | (empty) | Experimental. `1`: statement PDFs skip the Markdown step. Each page is rendered as an image, and a multimodal model reads the transactions straight from the images. The same checks follow. Works in server mode too |
| `LOCAL_ACCOUNTANT_MULTIMODAL_MODEL` | `glm-ocr` | The multimodal model used with `FEATURE_FLAG_MULTIMODAL`, e.g. `qwen3-vl:8b`. Pull it in Ollama first |
| `LOCAL_ACCOUNTANT_DIAGNOSTICS_DIR` | (empty) | A folder for diagnostics: each AI request's token and time counters (`requests.jsonl`), and what the statement reader showed the AI with its raw answer (`reader/<file>.json`). Holds the full text of your statements: keep it private. Ignored in server mode |

Launcher options: `uv run start.py --port 9000 --no-browser`.

## Server mode (hosted, several people)

The same app can run as a small hosted service, for example in Azure Container Apps:

- **Sign-in:** Easy Auth signs people in. The app reads who they are from the
  `X-MS-CLIENT-PRINCIPAL-ID` header that Easy Auth sets, and never in local mode.
- **Per-user data:** each person gets their own database file, `users/<id>/finance.db`. The
  container works on a local copy and saves it to Blob Storage after each change, because a
  container's disk doesn't survive a restart.
- **The AI** runs as a separate Ollama service that may sleep when idle. Scans wake it first; the
  status pill shows "AI on demand".

Try it on your Mac with Docker. It uses two made-up users, Azurite as Blob Storage, and your Mac's
Ollama:

```bash
docker compose up --build
```

Then open <http://localhost:8081> (alice) and <http://localhost:8082> (bob). The infrastructure for
Azure is in [`infra/`](infra/README.md).

| Variable (server mode) | Default | Notes |
|---|---|---|
| `LOCAL_ACCOUNTANT_MODE` | (empty) | `server` turns server mode on. Only use it behind Easy Auth (or the dev proxy in `compose.yaml`) |
| `LOCAL_ACCOUNTANT_BLOB_URL` | | Blob container URL, reached with the app's managed identity |
| `LOCAL_ACCOUNTANT_BLOB_CONNECTION_STRING` | | Instead of the URL: Azurite, the local emulator (container `LOCAL_ACCOUNTANT_BLOB_CONTAINER`, default `userdata`) |
| `LOCAL_ACCOUNTANT_STORAGE_DIR` | | Instead of the URL: a plain folder, for development |
| `LOCAL_ACCOUNTANT_LLM_URL`, `…_LLM_MODEL`, `…_PARSER_MODEL` | from Settings | The shared AI. Users can't change these in server mode |
| `LOCAL_ACCOUNTANT_LLM_WARMUP_SECONDS` | `300` | How long a scan waits for a sleeping AI to start |
| `LOCAL_ACCOUNTANT_MAX_SCAN_MB` | `200` | Upload limit per scan |

## More info

- [docs/EVAL.md](docs/EVAL.md): automated tests and the local AI's measured accuracy
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): components, scan flow, data model
- [docs/OPERATIONS.md](docs/OPERATIONS.md): running the hosted app, e.g. changing the AI model
- [docs/future-improvements.md](docs/future-improvements.md): shortcuts the hosted app takes on purpose, and what to do if they stop being enough
- [docs/pdf-extraction-options.md](docs/pdf-extraction-options.md): how the statement reader was chosen

Licensed under [AGPL-3.0](LICENSE). Uses PyMuPDF4LLM (AGPL-3.0).

Exchange rates come from the European Central
Bank's euro foreign exchange reference rates; CHF cross rates are calculated by Local
Accountant.
