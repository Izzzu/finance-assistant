# Reading statements without per-bank rules: options (October 2026)

> **Outcome (built 2026-10-16; page reader replaced 2026-10-19 and 2026-10-21).** The shipped
> reader differs from the recommendation below:
> - **PyMuPDF4LLM** (`app/pdf_pages.py`, since 2026-10-21) turns each page into Markdown, with
>   tables kept as tables. Its small layout model runs locally; no OCR. Before that it was
>   **pdfplumber** (2026-10-19 to 2026-10-21), with each amount labelled by its column header, and
>   **Docling** (2026-10-16 to 2026-10-19). The comparisons below show why each was replaced.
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

## Reader switch: pdfplumber → PyMuPDF4LLM (2026-10-21)

**Why.** pdfplumber didn't read some real statements well enough. PyMuPDF4LLM keeps tables as
Markdown tables, which is what the AI needs: each amount in the column of its header.

**The reader** (`app/pdf_pages.py`, the only module that knows the PDF library):

- **Size:** about 210 MB of packages (PyMuPDF with its layout models 105 MB, onnxruntime 76 MB,
  numpy, networkx), against 36 MB for pdfplumber.
- **Speed and memory:** about 0.1 s per statement on an M3 Pro, 2.9 s for 40 pages; peak memory
  about 450–540 MB, not growing with the number of pages. In the Azure image: 0.95 s including the
  import, 261 MB.
- **Telemetry:** ONNX Runtime, which runs the layout model, uploads usage events to
  `mobile.events.data.microsoft.com` by default. Measured: one HTTPS connection per run with the
  default, none with `ORT_DISABLE_TELEMETRY=1`. The module sets it before ONNX Runtime loads, and
  the Dockerfile sets it too.
- **License:** AGPL-3.0 (or Artifex's commercial license), so the app is AGPL-3.0.

**Results.** Same live test as below (`uv run pytest -m live -s`, `qwen3:8b`, temperature 0, fixed
seed), against pdfplumber's final check:

| Statement | pdfplumber | PyMuPDF4LLM |
|---|---|---|
| PostFinance (DE) | 14/14 ✅ | 14/14 ✅ |
| PostFinance (EN, real layout) | 5/5 ✅ | 0/5 ⚠️ |
| Swisscard | 6/8 ⚠️ | 7/8 ⚠️ |
| Wise (2 currencies) | 3/6 ⚠️ | 3/6 (balances follow) |
| UNSEEN neo-bank | 8/8 ✅ | 8/8 ✅ |
| UNSEEN cantonal bank | 7/7 ✅ | 7/7 ✅ |
| UNSEEN credit card | 6/6 ✅ | 6/6 ✅ |
| **Total** | 5/7, 49/54 rows | 4/7, 45/54 rows |

- **PostFinance (EN):** the AI read every row and amount correctly but wrote the dates as `190926`
  instead of `2026-09-19`, so every row was dropped as "without a date". The warnings show it.
- **Cantonal bank:** first 2/7. The AI copied the printed minus sign into `money_out` (`-23.40`),
  which turned expenses into income. Fixed generically: money in and out are read by their size,
  the field says the direction. Then 7/7.
- **Tried and dropped:** forcing `YYYY-MM-DD` with a pattern in the JSON schema. The AI then wrote
  `1909-26-20` for 19.09.26: the same misreading squeezed into the shape. That can produce a valid
  but wrong date without a warning, which is worse than a dropped row.
- **Caveat:** one run on 7 synthetic statements. Real statements are the honest test.

## Reader comparison: Docling vs pdfplumber (2026-10-19)

**Why.** Docling is heavy for a hosted setup:

- about 1.2 GB of packages (torch 555 MB, OpenCV 122 MB, SciPy, transformers, pandas…)
- plus 669 MB of models in `.models/`
- on Linux the torch wheels also pull in CUDA libraries

In this design the AI does the actual reading, and the checks use pdfplumber's text layer anyway.
So the question was whether a reader without models can show the page to the AI well enough. It
doesn't need to be perfect, only clear enough for the AI.

**The pdfplumber reader** (`pdf_import.page_lines`):

- **Size:** about 36 MB of packages (pdfplumber, pdfminer.six, pypdfium2, Pillow). No models.
- **What the AI sees:** one line per printed line, with ` | ` between columns. Continuation lines
  are indented.
- **Column labels:** each amount in a table is labelled with the column header it's printed under,
  for example `[Lastschrift] 87.35 | 03.09.26 | [Saldo] 9'762.65`. Plain text would lose that
  information. Docling's Markdown lost it too on two of the three layouts checked by hand
  (PostFinance, neo-bank); it kept a proper table for the cantonal bank.
  - **Headers** are found generically: the nearest line above that has two or more short labels
    without digits, and lines up with the amounts.
  - **Matching** an amount to a header: the headers overlap it, or sit within 40 pt of it.
  - **Pages without a header** use the previous page's.
- **Amounts inside running text** stay text and get no label, e.g. "Converted 200.00 CHF to
  212.40 EUR".
- The prompt describes this format.

**Results.** `qwen3:8b` on an M3 Pro (36 GB), temperature 0, fixed seed. One run per reader over
the 7 synthetic statements (54 rows):

| | Docling | pdfplumber |
|---|---|---|
| Statements read perfectly* | 5/7 | 5/7 |
| Balance check ✅ | 5/7 | 6/7 |
| Rows right | 49/54 | 50/54 |
| Reading the PDF, s/page | 1.33 (4.6 for the first file) | 0.02 |
| AI, s/page | 29.2 | 28.6 |
| Prompt tokens/page | 812 | 898 (+11%, the labels) |
| Start-up (imports + models) | 5.5 s | 0.2 s |
| Peak memory of the process | 940 MB | 64 MB |
| Packages + models on disk | 1.2 GB + 669 MB | 36 MB |
| Offline test suite | 68 s | 6 s |

\* every row right, nothing extra, and confirmed by the statement's own balances

| Statement | Docling | pdfplumber |
|---|---|---|
| PostFinance (DE) | 14/14 ✅ | 14/14 ✅ |
| PostFinance (EN, real layout) | 5/5 ✅ | 5/5 ✅ |
| Swisscard | 3/8 ⚠️ | 6/8 ⚠️ |
| Wise (2 currencies) | 6/6 ✅ | 4/6 ✅ (2 dates wrong) |
| UNSEEN neo-bank | 8/8 ✅ | 8/8 ✅ |
| UNSEEN cantonal bank | 7/7 ✅ | 7/7 ✅ |
| UNSEEN credit card | 6/6, balances not confirmed | 6/6 ✅ |

**What the misses were:**

- **Swisscard fails with both readers, for the same reason.** The card prints purchases as positive
  and the payment and refund as negative, and the model gets the direction wrong. The prompt
  mentions CR/credit but not a minus sign. That's a prompt fix, not a reader fix.
- **Wise with pdfplumber.** Wise prints each date on the line below its transaction, and the model
  used the previous date for two EUR rows. Amounts and balances were right, so the balance check
  still passed.

**Tried and dropped.** An empty line wherever the page leaves extra vertical space, to keep Wise's
dates with their rows. It made things worse: 4/7 statements and 45/54 rows, with PostFinance (EN)
dropping to 0/5. It was reverted.

**Caveats:**

- **Small sample.** One run per reader on 7 synthetic statements, so one statement either way is
  noise. A small change in the page text flipped PostFinance (EN) from 5/5 to 0/5.
- **Not fully unseen.** The column-matching rule was adjusted after looking at the "unseen"
  credit-card layout, whose headers are left-aligned over right-aligned amounts. For this reader,
  the three unseen layouts are therefore not fully unseen.
- **Real statements are the honest test.**

**Decision.** pdfplumber replaced Docling. Accuracy was the same on this set, it uses about 15×
less memory, needs no models, and saves about 1.8 GB of install. Docling was removed from the
dependencies.

**Final check with the shipped reader** (`uv run pytest -m live -s`, after Docling was removed):

- **Overall:** 5/7 statements read perfectly, 49/54 rows right. That's the same as Docling.
- **Perfect:** PostFinance (DE and EN), the three unseen layouts.
- **Swisscard:** 6/8 ⚠️, the sign problem above.
- **Wise:** 3/6 ⚠️, with 2 rows that don't follow the running balance. The checks flag it, so it
  shows as ⚠️ in the app instead of being saved silently.

**Next, if needed:** a prompt line saying that on credit cards a minus sign means money in (helps
Swisscard), and a look at Wise's below-the-row dates. Both can be measured with the same live test.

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
