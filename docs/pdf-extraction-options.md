# Reading statements without per-bank rules: options (October 2026)

> **Outcome (built 2026-10-16; page reader replaced 2026-10-19 and 2026-10-21).** The shipped
> reader differs from the recommendation below:
> - **PyMuPDF4LLM** (`app/pdf_pages.py`, since 2026-10-21) turns each page into Markdown, with
>   tables kept as tables. Its small layout model runs locally; no OCR. Before that it was
>   **pdfplumber** (2026-10-19 to 2026-10-21), with each amount labelled by its column header, and
>   **Docling** (2026-10-16 to 2026-10-19). The comparison below shows why each was replaced.
>   PyMuPDF4LLM is AGPL-3.0, so the app is AGPL-3.0 since then (the MIT requirement under "Goal"
>   no longer applies).
> - The **text model** (`qwen3:8b`, temperature 0, fixed seed) turns each page into JSON rows plus
>   the opening and closing balance.
> - **Generic checks** follow: every amount and running balance must be printed in the text
>   layer, and opening + movements = closing, or the running balances must follow row by row.
>
> Not built: the vision model (C), the second method with row-by-row agreement, and the
> date check against the text layer. The rule parser (A) was not kept as a fallback; it
> survives only as a test helper (`tests/reference_rules.py`). Stored rows are deduplicated by
> hash, so a re-scan adds nothing. The current design is in [ARCHITECTURE.md](ARCHITECTURE.md).
>
> The sections after the comparison are the analysis as written before the 2026-10-16 rebuild.
> "Current approach" there means the old rule-based reader.

## Multimodal reader behind a flag (2026-12-19)

Option C, without the text anchoring, is built behind `FEATURE_FLAG_MULTIMODAL=1`: no Markdown. All
page images go in one call to a multimodal model (`glm-ocr` by default, `LOCAL_ACCOUNTANT_MULTIMODAL_MODEL`
for another), with the same prompt rules, schema and checks. Live test, same 7 statements, M3 Pro:

| Model | Rows right | Statements perfect | Time per statement | What went wrong |
|---|---|---|---|---|
| `glm-ocr` (0.9B, F16) | 1/54 | 0/7 | 13–22 s (115 s when it loops) | Reads rows, dates and descriptions, but not which column an amount is in: amounts go to `money_in` and are copied into `balance`, or the balance is used as the amount. On PostFinance (DE) it kept adding empty rows until the answer was cut off. Some digits were misread (7424.91). The checks dropped every amount not printed in the PDF. |
| `qwen3-vl:8b` (thinking variant) | not measured | | | Thinks even with `think: false`, so the answer budget is spent before any JSON (cut off). Its reasoning named the columns correctly. The instruct variant (`qwen3-vl:8b-instruct`) isn't installed here. |

Neither the JSON-template prompt GLM-OCR is trained on nor dropping the schema constraint (`format`)
made glm-ocr assign the columns. It's an OCR model; this step needs a model that reasons about the
table.

## Reader comparison: all tools (2026-10-22)

The page reader only has to show it each page clearly enough for LLM to understand it.
We have tested seven readers on the same 7 synthetic statements
(54 transactions), on an M3 Pro.

**Without a model**, the same rules judge every reader's page text, per expected transaction: is the
amount in a cell of its own, does that cell's column header say money in or out (or is it a signed
amount column), and is the date printed on the same row? Plain text has no cells, so a line counts
as one cell without a header. **With the model**, the live test (`uv run pytest -m live -s`,
`qwen3:8b`, temperature 0, fixed seed) reads the statements end to end; it ran for the three
readers the app has shipped. Each reader runs in its own process; "first call" includes its imports
and model loading. The scripts (`compare/run.sh`) live in that exploration project.

| Reader | What the AI gets | License | In the Azure container | Install | Peak memory | Read all 7 (first call) | Own cell | Direction | Date on row | Live AI: rows, statements perfect |
|---|---|---|---|---|---|---|---|---|---|---|
| **PyMuPDF4LLM** 1.28 (shipped since 2026-10-21) | Markdown, tables as tables | AGPL-3.0 or commercial | yes | 209 MB | 440 MB | 0.59 s (0.87 s) | 52/54 | 44/54 | 41/54 | 49/54, 4/7 |
| **pdfplumber** + the app's column labels (2026-10-19 to 10-21) | lines, amounts labelled `[Header] 87.35` | MIT | yes | 41 MB | 54 MB | 0.07 s (0.25 s) | 54/54* | 54/54* | 41/54 | 49/54, 5/7 |
| **Docling** 2.137 (2026-10-16 to 10-19) | Markdown, tables where it finds them | MIT | yes, heavy | 1.3 GB + 1 GB models | 1.0 GB | 4.3 s (9.4 s) | 37/54 | 26/54 | 37/54 | 49/54, 5/7 |
| MarkItDown 0.1.8 | Markdown, tables only sometimes | MIT | yes | 149 MB | 200 MB | 0.16 s (1.1 s) | 37/54 | 11/54 | 21/54 | not run |
| Apple Vision (`RecognizeDocumentsRequest`) | OCR: tables with cells, else text | part of macOS | **no, Mac only** | built in | 146 MB | 2.2 s (34 s on its very first run, loading its models) | 38/54 | 13/54 | 25/54 | not run |
| pdfplumber, raw text + `extract_tables` | plain text (no tables found) | MIT | yes | 41 MB | 53 MB | 0.07 s (0.22 s) | 0/54 | 0/54 | 41/54 | not run |
| pypdfium2 | plain text | Apache-2.0 / BSD-3 | yes | 8 MB | 37 MB | 0.01 s (0.16 s) | 0/54 | 0/54 | 41/54 | not run |

\* pdfplumber's column rules were adjusted on these same statements, so for it they're not
unseen. The other readers have never seen them. Real statements are the honest test.

**What stands out:**

- **PyMuPDF4LLM** keeps almost every table. Two flaws: on Swisscard it took the "Saldo vorherige
  Rechnung" line as the header row (the real one, "Betrag CHF", is the bold row below), and on the
  neo-bank it merged "Money in" with "Balance". The AI read both statements right anyway.
- **Docling** lost the columns on PostFinance (DE) and the neo-bank, and has no headers on the
  credit card. It's also by far the heaviest.
- **MarkItDown** made a clean table for the neo-bank, but wrote PostFinance (DE) column by column
  (all dates, then all texts, then all amounts), and made each Wise row a table of its own. It
  also uses ONNX Runtime (through magika), with the same telemetry as below.
- **Apple Vision** reads the rendered page, so it can't run in the Linux container. Its tables merge
  columns ("Lastschrift Valuta" as one header, `87.35 03.09.26` in one cell), OCR drops separators
  (`9850.00`), and without a table it gives the text column by column.
- **Plain text** (raw pdfplumber, pypdfium2) has every amount but no columns: nothing says whether
  87.35 is money in, money out or a balance.
- **Dates on the row** top out at 41/54 for everyone: Wise prints each date on the line below its
  transaction, and the cantonal bank prints them as headings between rows.

**Live AI, per statement** (rows right; ✅ = confirmed by the statement's own balances):

| Statement | Docling | pdfplumber | PyMuPDF4LLM | PyMuPDF4LLM + date example |
|---|---|---|---|---|
| PostFinance (DE) | 14/14 ✅ | 14/14 ✅ | 14/14 ✅ | 14/14 ✅ |
| PostFinance (EN, real layout) | 5/5 ✅ | 5/5 ✅ | 0/5 ⚠️ | 4/5 ⚠️ |
| Swisscard | 3/8 ⚠️ | 6/8 ⚠️ | 7/8 ⚠️ | 7/8 ⚠️ |
| Wise (2 currencies) | 6/6 ✅ | 3/6 ⚠️ | 3/6 (balances follow) | 3/6 (balances follow) |
| UNSEEN neo-bank | 8/8 ✅ | 8/8 ✅ | 8/8 ✅ | 8/8 ✅ |
| UNSEEN cantonal bank | 7/7 ✅ | 7/7 ✅ | 7/7 ✅ | 7/7 ✅ |
| UNSEEN credit card | 6/6, balances not confirmed | 6/6 ✅ | 6/6 ✅ | 6/6 ✅ |
| **Total** | 49/54, 5/7 | 49/54, 5/7 | 45/54, 4/7 | 49/54, 4/7 |

Docling and pdfplumber ran on 2026-10-19 with that day's prompt; PyMuPDF4LLM on 2026-10-21/22.

- **PostFinance (EN) with PyMuPDF4LLM:** the AI read every row and amount but wrote the dates as
  `190926` instead of `2026-09-19`, so every row was dropped as "without a date" (with a warning
  each). A model quirk, not a reading problem: this reader's page text scores 5/5 on all three
  checks above. The prompt now says "always YYYY-MM-DD with a four-digit year … e.g. 19.09.26 ->
  2026-09-19", and the dates came out right. The remaining miss: the 37.60 purchase in the Debit
  column was booked as money in.
- **Cantonal bank with PyMuPDF4LLM:** first 2/7. The AI copied the printed minus sign into
  `money_out` (`-23.40`), which turned expenses into income. Fixed generically: money in and out
  are read by their size, since the field says the direction.
- **Swisscard, every reader:** the card prints purchases as positive and the payment and refund as
  negative, and the model gets the direction wrong. A prompt question, not a reader one.
- **Wise:** the dates below the rows. Amounts and balances were right, so the checks pass or flag it.
- **Tried and dropped:** an empty line wherever the page leaves extra space, to keep Wise's dates
  with their rows (pdfplumber; worse: 45/54, PostFinance (EN) 0/5), and forcing `YYYY-MM-DD` with a
  pattern in the JSON schema (the AI then wrote `1909-26-20` for 19.09.26: a misreading squeezed
  into the shape, which can give a valid but wrong date without a warning).
- **Small sample:** one run per reader on 7 synthetic statements, so one statement either way is
  noise. A small change in the page text once flipped PostFinance (EN) from 5/5 to 0/5.

**Decisions:**

- **use PyMuPDF4LLM:** pdfplumber didn't read some real statements well enough,
  and PyMuPDF4LLM keeps their tables. It lives in `app/pdf_pages.py`, the only module that knows
  the PDF library, so a later swap is a one-file change. In the Azure image it reads a page in under
  a second (0.95 s including the import) with 261 MB. Docling gives good results but it's the heaviest.
- **disable ONNX Runtime telemetry:** ONNX Runtime, which runs PyMuPDF's layout model, uploads usage events
  to `mobile.events.data.microsoft.com` by default.
- **License:** PyMuPDF4LLM is AGPL-3.0 (or Artifex's commercial license), so the app is AGPL-3.0.

## Goal

Extract transactions from **any** bank's PDF layout:
- **Local only.** Nothing is sent to cloud services.
- **License fits MIT.** Tools and models must be permissively licensed.
- **Verifiable.** Results are checked against the statement's own balances.

## Why the current approach struggles

`pdf_import.py` reads the PDF's text layer and applies layout rules: find the table header,
assign amounts to columns by x-position, attach following lines as description, and so on.

Each new layout breaks a different assumption. Examples:
- the date printed once per day
- left-aligned column headers
- balance shown only on the last row of a day
- `1 200.00` split at the space

Patching rule by rule doesn't scale to "any bank".

## The options

| # | Approach | How it works | Strengths | Weaknesses | License | Local cost |
|---|---|---|---|---|---|---|
| A | **Rules on the text layer** (today) | pdfplumber words + layout heuristics | Fast (<1 s), deterministic, exact digits | Brittle on new layouts | MIT | none |
| B | **Docling** (IBM, LF AI) | Layout analysis + table-structure model (TableFormer) turns PDF tables into cells. A tiny LLM call maps column headers to roles (date/credit/debit/…), then rows are built deterministically. | Structure-agnostic tables, runs on CPU, deterministic after mapping, exact digits from the text layer | Multi-line descriptions and date-less rows still need merging logic; statements that aren't real tables | Code MIT; models Apache-2.0 / CDLA-Permissive-2.0 | pip + PyTorch (~1–2 GB), ~2–10 s/page |
| C | **Vision LLM reads the page** (`qwen3-vl:8b` via Ollama) | Render page → image. The model returns JSON rows (date, value date, description, money in/out, balance) plus opening/closing balance. **Text-anchored:** the PDF's own text is given alongside the image, so digits come from the text layer, not from pixels. | Handles any layout, multi-line rows, date-less rows; understands "this is a balance line" | Slower; not bit-for-bit deterministic; can misread or invent rows, so it needs strict verification | Apache-2.0 | 6.1 GB model, ~30–90 s/page on a Mac |
| D | **OCR model to Markdown, then a text LLM** (`glm-ocr` → `qwen3:8b`) | Small document-OCR model turns each page/table into Markdown; the text LLM converts the Markdown table to JSON | Smaller vision model (2.7 GB), good table recognition | Two models, two error sources; same verification needs as C | GLM-OCR: MIT (weights), Apache-2.0 (code) | 2.7 GB + existing qwen3:8b |
| E | **Classic OCR** (Tesseract / RapidOCR) | Pixels → words with positions | Needed only for **scanned** PDFs | Gives the same word list as the text layer, so it doesn't solve structure | Apache-2.0 | small |

**Excluded for licensing:**
- **MinerU** model weights: AGPL-3.0.
- **Marker / Surya:** model weights carry usage restrictions. Re-check if they come up again.
- **Gemma, Llama vision:** custom, non-OSI licenses.

## Recommendation: "AI reads, rules verify"

Make the reader structure-agnostic and keep it **checkable**:

1. **Extract with two independent methods.**
   - **B (Docling tables)** is the deterministic primary method when the PDF has real tables.
   - **C (qwen3-vl:8b, text-anchored)** is the layout-agnostic method that works on anything.
2. **Verify with generic rules.** These are the same for every bank, with no per-bank code:
   - every amount and date must exist in the page's text layer, so hallucinated rows are rejected
   - running balance continuity, and opening + movements = closing
   - **agreement:** rows that both methods found identically are ✅; differences are flagged
     on that row for you to confirm with ✎
3. **Determinism where it matters.**
   - Temperature 0 and a fixed seed.
   - The result is stored per file hash, so re-scanning the same file gives the same rows.
   - The balance check, not the model, decides ✅ or ⚠️.
4. **The current rules (A)** stay as a fast third opinion and as an offline fallback.

## Proposed bake-off (before rebuilding)

Score A, B, C and D on:
- the synthetic statements in `tests/statements.py`, including the English PostFinance layout
- **your real statements, run locally.** A scoring script prints only metrics (rows found,
  balance check, agreement between methods, seconds per page), with no names or amounts.

Downloads needed, all local:

| Item | Size | Used by |
|---|---|---|
| `qwen3-vl:8b` | 6.1 GB | C |
| `glm-ocr` | 2.7 GB | D |
| `docling` + PyTorch | ~1–2 GB, pinned and hash-checked | B |

Choose by: balance check passes on real statements, then speed.

## Sources

- [Docling: MIT, LF AI & Data](https://simple-repository.app.cern.ch/project/docling)
- [Granite-Docling, Apache-2.0](https://www.ibm.com/granite/docs/models/docling)
- [Docling technical report](https://arxiv.org/abs/2408.09869v1)
- [Ollama: qwen3-vl](https://ollama.com/library/qwen3-vl)
- [Ollama: glm-ocr](https://ollama.com/library/glm-ocr)
- [Best open-source OCR models 2026 (Roboflow)](https://roboflow.com/blog/best-open-source-ocr-models)
- [Open-source VLMs 2026 (BentoML)](https://www.bentoml.com/blog/multimodal-ai-a-guide-to-open-source-vision-language-models)
- [MinerU2.5 paper](https://arxiv.org/pdf/2509.22186)
- [ParseBench (document parsing benchmark)](https://arxiv.org/pdf/2604.08538)
- License checks: Hugging Face model cards and GitHub license API, 2026-10-16
