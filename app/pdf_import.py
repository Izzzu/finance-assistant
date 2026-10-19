"""Bank and credit-card statement PDFs -> transactions, for any layout. No bank-specific rules.

  1. pdfplumber reads the PDF's own text layer -> each page as text lines, with every amount in a table
     labelled with the column header it's printed under ("[Money out] 87.35")
  2. a local LLM (Ollama) turns each page into JSON transactions
  3. generic checks, the same for every bank:
     - every amount must be printed in the PDF's text layer (rows the PDF doesn't contain are dropped)
     - opening + movements = closing, or each running balance follows from the row before

No models are needed to read the PDF, and the PDF itself never leaves this computer.
"""
from __future__ import annotations

import datetime
import io
import json
import logging
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, TypedDict

import pdfplumber

import llm
from domain import JSON, BalanceCheck, ReadError, ReadResult, Settings, StatementTxn
from importer import parse_amount
from textutil import last4

DEFAULT_PARSER_MODEL = "qwen3:8b"
log = logging.getLogger("local_accountant.pdf")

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

# How a page is shown to the AI (see page_lines)
PAGE_FORMAT = ('as text: one line per printed line, " | " between columns, and each amount in a table preceded '
               "by its column header in square brackets, e.g. [Money out] 87.35")

INSTRUCTIONS = """You read one page of a bank or credit-card statement (%s) and return its
transactions as JSON.
- One entry per transaction. Every table row that has an amount (in a credit, debit, in, out or amount
  column) is its own transaction, EVEN IF ITS DATE CELL IS EMPTY - an empty date only means "same day as
  the row above". Never merge two rows: a transaction has money_in OR money_out, never both.
- A description often spans several lines within one row: join those lines.
- date: YYYY-MM-DD. If there is a Value / Valuta column, use that date. On credit-card statements use the
  transaction (purchase) date. If a row has no date printed, use the previous row's date.
- money_in / money_out: positive numbers, exactly as printed. Salary, refunds, money received and card
  payments received are money_in; purchases and payments are money_out. On credit-card statements purchases
  are money_out, and amounts marked CR / credit / payment received are money_in.
- balance: the running balance printed on that row, else null. currency: the row's currency, else null.
- Opening/previous balance, closing/new balance, carried/brought forward lines, totals and summaries are NOT
  transactions. Put opening and closing balance into "statement" if the page shows them.
- statement.bank: the bank or card issuer's name. statement_type: credit_card or bank_account.
- Copy digits exactly. Never invent anything. If the page has no transactions, return an empty list.""" % PAGE_FORMAT

NUM_RE = re.compile(r"\d{1,3}(?:[ '’, ]\d{3})+[.,]\d{2}|\d+[.,]\d{2}")

AMOUNT_RE = re.compile(r"[(+\-−]?(?:\d{1,3}(?:['’,.]\d{3})+|\d+)[.,]\d{2}[)\-]?")  # one printed word
SIGNS = {"CR", "DR", "Cr", "Dr", "-", "+"}


@dataclass(frozen=True)
class Page:
    """One PDF page: the text shown to the AI (see page_lines) and the PDF's own text layer."""
    number: int
    content: str
    text: str


class PageTrace(TypedDict):
    """What happened on one page (shown by `start.py --read`)."""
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


# ------------------------------------------------------------------ 1. pdfplumber: page -> text for the AI

def read_pages(data: bytes) -> list[Page]:
    """PDF bytes -> [Page]: the text shown to the AI and the text layer the checks use."""
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        pages: list[Any] = list(pdf.pages)  # pdfplumber has no type hints
        texts = [str(p.extract_text() or "") for p in pages]
        if not any(t.strip() for t in texts):
            raise ReadError("This PDF is a scanned image. Scanned statements can't be read yet.")
        return [Page(i + 1, shown, text) for i, (shown, text) in enumerate(zip(page_lines(pages), texts))]


@dataclass
class _Cell:
    """Words printed close together on one line. An amount in a table is a cell of its own."""
    x0: float
    x1: float
    text: str
    amount: bool


def _cells(words: list[dict[str, Any]]) -> list[_Cell]:
    """One printed line -> cells. A gap wider than half the line height starts a new cell."""
    gap = max(float(w["bottom"]) - float(w["top"]) for w in words) / 2
    ws = sorted(words, key=lambda w: float(w["x0"]))
    cells: list[_Cell] = []
    for i, w in enumerate(ws):
        text, x0, x1 = str(w["text"]), float(w["x0"]), float(w["x1"])
        prev = cells[-1] if cells else None
        near = prev is not None and x0 - prev.x1 <= gap
        nxt = ws[i + 1] if i + 1 < len(ws) else None
        before_amount = nxt is not None and bool(AMOUNT_RE.fullmatch(str(nxt["text"]))) \
            and float(nxt["x0"]) - x1 <= 2 * gap
        if prev and near and re.fullmatch(r"[(+\-−]?\d{1,3}", prev.text) and re.match(r"\d{3}[.,'’]", text):
            prev.text, prev.x1, prev.amount = prev.text + " " + text, x1, True  # "1 234,56"
        elif AMOUNT_RE.fullmatch(text):
            if prev and x0 - prev.x1 <= 2 * gap and re.fullmatch(r"[A-Z]{3}", prev.text):
                prev.text, prev.x1, prev.amount = prev.text + " " + text, x1, True  # "CHF 87.35"
            elif prev and near and not prev.amount:
                prev.text, prev.x1 = prev.text + " " + text, x1  # inside running text: "Converted 200.00 CHF to"
            else:
                cells.append(_Cell(x0, x1, text, True))
        elif prev and near and not (prev.amount and re.fullmatch(r"[A-Z]{3}", text) and before_amount):
            if prev.amount and text not in SIGNS and not re.fullmatch(r"[A-Z]{3}", text):
                prev.amount = False  # an amount followed by more words is running text
            prev.text, prev.x1 = prev.text + " " + text, x1  # next word, or "87.35 CR" / "87.35 EUR"
        else:
            cells.append(_Cell(x0, x1, text, False))
    return cells


def _lines(page: Any) -> list[list[_Cell]]:
    """A page's words grouped into printed lines, top to bottom."""
    rows: list[list[dict[str, Any]]] = []
    for w in sorted(page.extract_words(), key=lambda w: float(w["top"])):
        if rows and float(w["top"]) - float(rows[-1][0]["top"]) <= 3:
            rows[-1].append(w)
        else:
            rows.append([w])
    return [_cells(r) for r in rows]


def _is_header(cells: list[_Cell]) -> bool:
    """Column headers: two or more short labels without digits."""
    return len(cells) >= 2 and all(len(c.text.split()) <= 4 and not re.search(r"\d", c.text) for c in cells)


def _column(header: list[_Cell], amount: _Cell) -> _Cell | None:
    """The header an amount is printed under: the nearest one, overlapping or at most 40 pt away
    (headers are often left-aligned over right-aligned amounts)."""
    def dist(h: _Cell) -> float:
        return max(0.0, h.x0 - amount.x1, amount.x0 - h.x1)
    fits = [h for h in header if dist(h) <= 40]
    return min(fits, key=lambda h: (dist(h), abs(h.x0 + h.x1 - amount.x0 - amount.x1)), default=None)


def page_lines(pages: list[Any]) -> list[str]:
    """Each pdfplumber page as text: one line per printed line, " | " between columns, and each amount in
    a table labelled with the column header it's printed under, e.g. "[Money out] 87.35". The nearest
    header line above that fits the amounts is used; a page without one uses the previous page's.
    It doesn't need to be perfect, only clear enough for the AI: the checks catch what it gets wrong."""
    out: list[str] = []
    header: list[_Cell] | None = None
    for page in pages:
        lines = _lines(page)
        left = min((cells[0].x0 for cells in lines), default=0.0)
        shown: list[str] = []
        for i, cells in enumerate(lines):
            amounts = [c for c in cells if c.amount]
            need = min(2, len(amounts))
            found = next((h for h in [*reversed(lines[:i]), *([header] if header else [])]
                          if _is_header(h) and sum(1 for a in amounts if _column(h, a)) >= need), None) \
                if amounts else None
            if found:
                header = found
            parts: list[str] = []
            for c in cells:
                col = _column(found, c) if found and c.amount else None
                parts.append("[%s] %s" % (col.text, c.text) if col else c.text)
            shown.append(("    " if cells[0].x0 - left > 12 else "") + " | ".join(parts))
        out.append("\n".join(shown))
    return out


# ------------------------------------------------------------------ 2. LLM -> JSON

def llm_page(settings: Settings, page: Page, n_pages: int, last_date: str | None) -> str:
    """Ask the local model for one page's transactions. Returns the model's raw JSON text."""
    hint = " The last transaction date on the previous page was %s." % last_date if last_date else ""
    prompt = "%s\n\nThis is page %d of %d.%s\n\n----- PAGE (text) -----\n%s" % (
        INSTRUCTIONS, page.number, n_pages, hint, page.content[:20000])
    return llm.chat(settings, [{"role": "user", "content": prompt}], SCHEMA, timeout=900,
                    model=settings.get("parser_model") or DEFAULT_PARSER_MODEL,
                    options={"num_ctx": 16384, "num_predict": 6000})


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
    so what the AI was shown and its answers can be printed.
    """
    n = 0

    def step(page: int, stage: str) -> None:
        if progress:
            progress(page, n, stage)

    step(0, "Reading the statement…")
    pages = read_pages(data)
    n = len(pages)
    full_text = "\n".join(p.text for p in pages)
    warnings: list[str] = []
    out: list[StatementTxn] = []
    bank_name: str | None = None
    statement_currency: str | None = None
    is_credit_card = False
    opening: float | None = None
    closing: float | None = None
    last_date: str | None = None
    printed = text_numbers(full_text)  # every amount printed anywhere in the PDF

    for page in pages:
        step(page.number, "Reading page %d of %d…" % (page.number, n))
        try:
            answer = llm_page(settings, page, n, last_date)
            obj: JSON = json.loads(answer)
        except (llm.LLMError, ValueError) as e:
            if isinstance(e, llm.LLMError) and e.kind in ("unreachable", "refused"):
                raise
            log.warning("page %d of a statement could not be read: %s", page.number, e)
            warnings.append("Page %d couldn't be read, so its transactions may be missing." % page.number)
            if trace is not None:
                trace.append(PageTrace(page=page.number, content=page.content, answer=None, error=str(e)))
            continue
        if trace is not None:
            trace.append(PageTrace(page=page.number, content=page.content, answer=answer, error=None))

        st: JSON = obj.get("statement") or {}
        bank_name = bank_name or (_text(st.get("bank")).strip()[:40] or None)
        is_credit_card = is_credit_card or st.get("statement_type") == "credit_card"
        statement_currency = statement_currency or (_text(st.get("currency")).upper()[:3] or None)
        if opening is None:
            opening = _num(st.get("opening_balance"))
        closing = _num(st.get("closing_balance")) if _num(st.get("closing_balance")) is not None else closing

        rows: list[JSON] = obj.get("transactions") or []
        for t in rows:
            amount = round((_num(t.get("money_in")) or 0) - (_num(t.get("money_out")) or 0), 2)
            description = re.sub(r"\s+", " ", _text(t.get("description"))).strip()[:300]
            if not amount:
                continue
            if round(abs(amount), 2) not in printed:  # the model can't add money that isn't printed
                log.warning("page %d: dropped a row whose amount %.2f isn't printed in the PDF", page.number, amount)
                warnings.append("Page %d: skipped a row that isn't on the statement (%s, %.2f)."
                                % (page.number, description[:40], amount))
                continue
            date = _iso(t.get("date")) or last_date
            if date is None:
                warnings.append("Page %d: skipped a row without a date (%s)." % (page.number, description[:40]))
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
