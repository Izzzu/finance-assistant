"""Bank and credit-card statement PDFs -> transactions, for any layout. No bank-specific rules.

  1. pdf_pages reads the PDF's own text layer -> each page as Markdown, with tables as Markdown tables
  2. a local LLM (Ollama) turns the whole statement, in one call, into JSON transactions
  3. generic checks, the same for every bank:
     - every amount must be printed in the PDF's text layer (rows the PDF doesn't contain are dropped)
     - opening + movements = closing, or each running balance follows from the row before

With FEATURE_FLAG_MULTIMODAL=1, steps 1 and 2 change: there is no Markdown. Each page is rendered as
an image, and a multimodal model (glm-ocr unless LOCAL_ACCOUNTANT_MULTIMODAL_MODEL names another) reads
the transactions straight from all the page images, in one call. The checks in step 3 are the same,
still against the PDF's own text layer.

The PDF itself never leaves this computer.
"""
from __future__ import annotations

import base64
import datetime
import json
import logging
import math
import os
import re
from collections.abc import Callable, Sequence
from typing import TypedDict

import llm
from domain import JSON, BalanceCheck, ReadError, ReadResult, Settings, StatementTxn
from importer import parse_amount
from pdf_pages import FORMAT, IMAGE_FORMAT, PageImage, Size, read_page_images, read_pages
from textutil import last4

DEFAULT_PARSER_MODEL = "qwen3:14b"
log = logging.getLogger("local_accountant.pdf")

MULTIMODAL_FLAG = "FEATURE_FLAG_MULTIMODAL"
MULTIMODAL_MODEL_ENV = "LOCAL_ACCOUNTANT_MULTIMODAL_MODEL"
DEFAULT_MULTIMODAL_MODEL = "glm-ocr"


def multimodal() -> bool:
    """FEATURE_FLAG_MULTIMODAL=1: a multimodal model reads the page images; no Markdown step."""
    return os.environ.get(MULTIMODAL_FLAG, "").strip().lower() in ("1", "true", "yes", "on")


def multimodal_model() -> str:
    return os.environ.get(MULTIMODAL_MODEL_ENV, "").strip() or DEFAULT_MULTIMODAL_MODEL


def reader_model(settings: Settings) -> str:
    """The model that reads statement PDFs: the multimodal one when the flag is on, else the parser model."""
    return multimodal_model() if multimodal() else settings.get("parser_model") or DEFAULT_PARSER_MODEL

# The whole statement goes to the model in one call, so a transaction split across a page break or
# over several lines is never cut between calls. Everything has to fit the context window the hosted
# GPU is pinned to (llm.SERVER_NUM_CTX): Ollama silently drops the start of a prompt that doesn't
# fit, which would lose transactions, so a statement whose Markdown is too long is refused instead.
PARSER_NUM_PREDICT = 8000  # tokens kept for the JSON answer (a cut-off answer is a visible error)
# Keep prompt + answer inside the context. At ~3 characters per token for dense tables and numbers,
# and leaving ~2000 characters for the instructions:
MAX_CONTENT_CHARS = (llm.SERVER_NUM_CTX - PARSER_NUM_PREDICT) * 3 - 2000  # ≈ 23k characters

# Page images share that context. A vision model makes one token of each patch of about 28 × 28 pixels
# (GLM-OCR; Qwen3-VL's 32 × 32 patches make fewer). The pages are rendered at the highest DPI, up to
# IMAGE_MAX_DPI, at which all of them fit next to the instructions (~600 tokens) and the answer. Below
# IMAGE_MIN_DPI small print gets hard to read, so a statement that would need it is refused instead.
IMAGE_PATCH = 28
IMAGE_MAX_DPI = 150
IMAGE_MIN_DPI = 100
MAX_IMAGE_TOKENS = llm.SERVER_NUM_CTX - PARSER_NUM_PREDICT - 1000  # ≈ 7400 tokens: 5 A4 pages at 100 dpi

SCHEMA: JSON = {
    "type": "object", "required": ["statement", "transactions"],
    "properties": {
        "statement": {
            "type": "object",
            "required": ["bank", "statement_type", "currency", "opening_balance", "closing_balance"],
            "properties": {
                "bank": {"type": ["string", "null"]},
                "statement_type": {"type": "string", "enum": ["bank_account", "credit_card"]},
                "currency": {"type": ["string", "null"]},
                "opening_balance": {"type": ["number", "null"]},
                "closing_balance": {"type": ["number", "null"]}}},
        "transactions": {"type": "array", "items": {
            "type": "object",
            "required": ["date", "description", "money_in", "money_out", "balance", "currency"],
            "properties": {
                "date": {"type": "string"},
                "description": {"type": "string"},
                "money_in": {"type": ["number", "null"]},
                "money_out": {"type": ["number", "null"]},
                "balance": {"type": ["number", "null"]},
                "currency": {"type": ["string", "null"]}}}}},
}

_INSTRUCTIONS = """You read a whole bank or credit-card statement (%s), which may run across several
pages, and return all of its transactions as JSON.
- One entry per transaction. Every table row that has an amount (in a credit, debit, in, out or amount
  column) is its own transaction, EVEN IF ITS DATE CELL IS EMPTY - an empty date only means "same day as
  the row above". Never merge two rows: a transaction has money_in OR money_out, never both.
- A description often spans several lines, and a single transaction may be split across a page break:
  join those lines into one transaction, never two.
- date: always YYYY-MM-DD with a four-digit year, whatever format the statement prints, e.g. 19.09.26 ->
  2026-09-19, 3 Sep 2026 -> 2026-09-03. Never copy the printed format or leave out the dashes.
  If there is a Value / Valuta column (PostFinance statements), use that date. On credit-card statements use the
  transaction (purchase) date. If a row has no date printed, use the previous row's date.
- money_in / money_out: positive numbers, exactly as printed, and can also be marked as Debit/Credit. Salary, refunds, money received and card
  payments received are money_in; purchases and payments are money_out. On credit-card statements purchases
  are money_out, and amounts marked CR / credit / payment received are money_in.
- balance: the running balance printed on that row, else null. currency: the row's currency, else null.
- Opening/previous balance, closing/new balance, carried/brought forward lines, totals and summaries are NOT
  transactions. Put opening and closing balance into "statement" if the statement shows them.
- statement.bank: the bank or card issuer's name. statement_type: credit_card or bank_account.
- Copy digits exactly. Never invent anything. If there are no transactions, return an empty list."""
INSTRUCTIONS = _INSTRUCTIONS % FORMAT
IMAGE_INSTRUCTIONS = _INSTRUCTIONS % IMAGE_FORMAT

NUM_RE = re.compile(r"\d{1,3}(?:[ '’, ]\d{3})+[.,]\d{2}|\d+[.,]\d{2}")


class PageTrace(TypedDict):
    """What the AI was shown and answered (shown by `start.py --read`); `page` is the page count."""
    page: int
    content: str
    answer: str | None
    error: str | None


class BalanceRow(TypedDict):
    amount: float
    balance: float | None
    currency: str


Progress = Callable[[int, int, str], None]
"""progress(page, pages, stage)"""


# ------------------------------------------------------------------ 2. LLM -> JSON

def llm_statement(settings: Settings, markdown: str, n_pages: int) -> str:
    """Ask the local model for the whole statement's transactions in one call. Returns raw JSON text."""
    pages = "" if n_pages <= 1 else (
        " The statement has %d pages, separated by '----- PAGE n -----' markers; return the "
        "transactions from every page, in order." % n_pages)
    prompt = "%s%s\n\n----- STATEMENT -----\n%s" % (INSTRUCTIONS, pages, markdown)
    return llm.chat(settings, [{"role": "user", "content": prompt}], SCHEMA, timeout=900,
                    model=settings.get("parser_model") or DEFAULT_PARSER_MODEL,
                    options={"num_ctx": llm.SERVER_NUM_CTX, "num_predict": PARSER_NUM_PREDICT})


def llm_statement_images(settings: Settings, images: Sequence[bytes]) -> str:
    """Ask the multimodal model for the whole statement's transactions in one call, straight from the
    page images (PNG, in page order). Returns raw JSON text."""
    pages = "" if len(images) <= 1 else (
        " The statement has %d pages, one image per page, in order; return the transactions from every "
        "page, in order." % len(images))
    message: llm.Message = {"role": "user", "content": IMAGE_INSTRUCTIONS + pages,
                            "images": [base64.b64encode(png).decode("ascii") for png in images]}
    return llm.chat(settings, [message], SCHEMA, timeout=900, model=multimodal_model(),
                    options={"num_ctx": llm.SERVER_NUM_CTX, "num_predict": PARSER_NUM_PREDICT})


def image_tokens(width: int, height: int) -> int:
    """About how many tokens a vision model makes of an image this many pixels wide and high."""
    return math.ceil(width / IMAGE_PATCH) * math.ceil(height / IMAGE_PATCH)


def image_dpi(sizes: Sequence[Size]) -> int:
    """The DPI to render the pages at (their sizes in points): the sharpest at which all of them fit the
    context together. A statement that only fits below IMAGE_MIN_DPI is refused with ReadError."""
    def tokens(dpi: int) -> int:
        return sum(image_tokens(math.ceil(w * dpi / 72), math.ceil(h * dpi / 72)) for w, h in sizes)

    for dpi in range(IMAGE_MAX_DPI, IMAGE_MIN_DPI - 1, -1):
        if tokens(dpi) <= MAX_IMAGE_TOKENS:
            return dpi
    a4 = MAX_IMAGE_TOKENS // image_tokens(math.ceil(595 * IMAGE_MIN_DPI / 72), math.ceil(842 * IMAGE_MIN_DPI / 72))
    raise ReadError(
        "This statement is too long to read in one go (%d pages; about %d A4 pages fit). Please split it "
        "into shorter statements and upload them separately." % (len(sizes), a4))


def _iso(s: object) -> str | None:
    text = str(s or "").strip()
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d.%m.%y", "%d/%m/%Y"):
        try:
            return datetime.datetime.strptime(text[:10], fmt).date().isoformat()
        except ValueError:
            pass
    return None


def _num(v: object) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _text(v: object) -> str:
    return "" if v is None else str(v)


# ------------------------------------------------------------------ 3. checks

def text_numbers(text: str) -> set[float]:
    """Every amount printed in a text, as absolute values rounded to cents."""
    out: set[float] = set()
    for m in NUM_RE.findall(text):
        v = parse_amount(m)
        if v is not None:
            out.add(round(abs(v), 2))
    return out


def _continuity(rows: Sequence[BalanceRow]) -> tuple[int, int] | None:
    """(rows whose running balance doesn't follow from the previous row, rows checked); best direction."""
    best: tuple[int, int] | None = None
    for order in (list(rows), list(reversed(rows))):
        bad, checked = 0, 0
        prev: float | None = None
        for r in order:
            balance = r["balance"]
            if balance is None:
                continue
            if prev is not None:
                checked += 1
                if abs(prev + r["amount"] - balance) > 0.01:
                    bad += 1
            prev = balance
        if checked and (best is None or bad < best[0]):
            best = (bad, checked)
    return best


def running_balance_errors(rows: Sequence[BalanceRow]) -> int | None:
    """How many rows' running balance doesn't follow from the row before (per currency).

    None if the rows carry no running balances, so there is nothing to check.
    """
    by_cur: dict[str, list[BalanceRow]] = {}
    for r in rows:
        by_cur.setdefault(r["currency"], []).append(r)
    results = [c for c in (_continuity(g) for g in by_cur.values()) if c]
    return sum(bad for bad, _ in results) if results else None


def _verify(rows: Sequence[StatementTxn], opening: float | None, closing: float | None, liability: bool,
            warnings: list[str]) -> tuple[BalanceCheck, float | None]:
    if opening is not None and closing is not None and len({r["currency"] for r in rows}) <= 1:
        total = round(sum(r["amount"] for r in rows), 2)
        diff = round(opening + total - closing, 2)
        if liability:  # credit card: the balance is what you owe
            diff_l = round(opening - total - closing, 2)
            if abs(diff_l) < abs(diff):
                diff = diff_l
        if abs(diff) < 0.01:
            return "ok", 0.0
        warnings.append("Balances don't match: opening %.2f + movements %.2f ≠ closing %.2f "
                        "(difference %.2f). A row may be missing or misread." % (opening, total, closing, diff))
        return "diff", diff
    bad = running_balance_errors(rows)
    if bad is not None:
        if bad == 0:
            return "ok", 0.0
        warnings.append("%d row(s) don't match the running balance; a row may be missing or misread." % bad)
        return "diff", None
    return "none", None


# ------------------------------------------------------------------ the whole thing

def parse_pdf(data: bytes, settings: Settings, default_currency: str = "CHF", progress: Progress | None = None,
              trace: list[PageTrace] | None = None) -> ReadResult:
    """Statement PDF -> transactions, statement balances, balance check and warnings.

    progress(page, pages, stage) reports what's happening; trace receives one PageTrace per page,
    so what the AI was shown and its answers can be printed. With FEATURE_FLAG_MULTIMODAL the AI is
    shown the page images, and the trace says so instead of holding them.
    """
    n = 0

    def step(page: int, stage: str) -> None:
        if progress:
            progress(page, n, stage)

    step(0, "Reading the statement…")
    # One call for the whole statement, so a row split across a page break stays together. Refuse a
    # statement too long to fit the context rather than lose its tail. `shown` is what the AI is shown,
    # for the trace: the Markdown, or a line about each page image.
    images: list[PageImage] | None = None
    if multimodal():
        images = read_page_images(data, image_dpi)
        n = len(images)
        texts = [p.text for p in images]
        shown = "\n".join("----- PAGE %d ----- (an image, %d × %d pixels at %d dpi, for %s)"
                          % (p.number, p.width, p.height, p.dpi, multimodal_model()) for p in images)
    else:
        pages = read_pages(data)
        n = len(pages)
        texts = [p.text for p in pages]
        shown = "\n\n".join(  # pages joined with markers
            p.content if n == 1 else "----- PAGE %d -----\n%s" % (p.number, p.content) for p in pages)
        if len(shown) > MAX_CONTENT_CHARS:
            raise ReadError(
                "This statement is too long to read in one go (%d pages, %d characters; the limit is about "
                "%d). Please split it into shorter statements and upload them separately."
                % (n, len(shown), MAX_CONTENT_CHARS))
    full_text = "\n".join(texts)
    warnings: list[str] = []
    out: list[StatementTxn] = []
    printed = text_numbers(full_text)  # every amount printed anywhere in the PDF

    step(n, "The AI is reading the statement…")
    try:
        answer = (llm_statement(settings, shown, n) if images is None
                  else llm_statement_images(settings, [p.png for p in images]))
        obj: JSON = json.loads(answer)
    except llm.LLMError:
        if trace is not None:
            trace.append(PageTrace(page=n, content=shown, answer=None, error="the local AI failed"))
        raise
    except ValueError as e:  # the model's answer wasn't valid JSON
        if trace is not None:
            trace.append(PageTrace(page=n, content=shown, answer=None, error=str(e)))
        raise llm.LLMError("the statement parser returned invalid JSON: %s" % e, "invalid") from e
    if trace is not None:
        trace.append(PageTrace(page=n, content=shown, answer=answer, error=None))

    st: JSON = obj.get("statement") or {}
    bank_name: str | None = _text(st.get("bank")).strip()[:40] or None
    is_credit_card = st.get("statement_type") == "credit_card"
    statement_currency: str | None = _text(st.get("currency")).upper()[:3] or None
    opening = _num(st.get("opening_balance"))
    closing = _num(st.get("closing_balance"))
    last_date: str | None = None

    rows: list[JSON] = obj.get("transactions") or []
    for t in rows:
        # the field says the direction; answers sometimes still carry the printed minus sign
        amount = round(abs(_num(t.get("money_in")) or 0) - abs(_num(t.get("money_out")) or 0), 2)
        description = re.sub(r"\s+", " ", _text(t.get("description"))).strip()[:300]
        if not amount:
            continue
        if round(abs(amount), 2) not in printed:  # the model can't add money that isn't printed
            log.warning("dropped a row whose amount %.2f isn't printed in the PDF", amount)
            warnings.append("Skipped a row that isn't on the statement (%s, %.2f)." % (description[:40], amount))
            continue
        date = _iso(t.get("date")) or last_date
        if date is None:
            warnings.append("Skipped a row without a date (%s)." % description[:40])
            continue
        last_date = date
        balance = _num(t.get("balance"))
        if balance is not None and round(abs(balance), 2) not in printed:
            balance = None  # a balance that isn't printed was made up
        currency = _text(t.get("currency")).upper()[:3] or statement_currency or default_currency
        out.append(StatementTxn(date=date, description=description or "(no description)", amount=amount,
                                currency=currency, balance=balance, source="llm"))

    if opening is not None and round(abs(opening), 2) not in printed:
        warnings.append("Couldn't confirm the statement's opening balance.")
        opening = None
    if closing is not None and round(abs(closing), 2) not in printed:
        warnings.append("Couldn't confirm the statement's closing balance.")
        closing = None

    check, diff = _verify(out, opening, closing, is_credit_card, warnings)
    bank = bank_name or "Bank"
    account_end = last4(full_text)
    dates = sorted(r["date"] for r in out)
    return ReadResult(bank=bank, account=bank + (" …" + account_end if account_end else ""), transactions=out,
                      period_from=dates[0] if dates else None, period_to=dates[-1] if dates else None,
                      opening=opening, closing=closing, liability=is_credit_card, balance_check=check,
                      balance_diff=diff, warnings=warnings)
