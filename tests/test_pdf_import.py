"""Statement reader: page reader (real) -> AI (simulated, see conftest.FakeParserAI) -> generic checks (real)."""
import io
import json

import pytest

import llm
import pdf_import
import statements
import unseen_layouts

S = {"llm_url": "http://127.0.0.1:11434", "llm_model": "qwen3:14b", "parser_model": "qwen3:14b"}


def _check(fn, bank):
    data, expected = fn()
    r = pdf_import.parse_pdf(data, S)
    got = sorted((t["date"], t["amount"], t["currency"]) for t in r["transactions"])
    assert got == sorted((d, round(a, 2), c) for d, a, c, _ in expected)
    assert r["bank"] == bank and r["balance_check"] == "ok", r["warnings"]
    return r


def column_of(markdown, value):
    """The header of the Markdown table column a cell with exactly this value is in."""
    header = None
    for line in markdown.splitlines():
        if not line.startswith("|"):
            header = None
            continue
        if set(line.strip()) <= set("|-"):
            continue
        cells = [c.strip("* ") for c in line.strip()[1:-1].split("|")]  # "||x|" starts with an empty cell
        if header is None:
            header = cells
        elif value in cells:
            return header[cells.index(value)]
    return None


def test_reader_keeps_amounts_under_their_column():
    page = pdf_import.read_pages(statements.postfinance()[0])[0]
    assert "7'450.00" in page.text  # the PDF's own text layer, used to verify amounts
    assert column_of(page.content, "7'450.00") == "Gutschrift"
    assert column_of(page.content, "2'100.00") == "Lastschrift"
    assert column_of(page.content, "11'950.00") == "Saldo"
    neo = pdf_import.read_pages(unseen_layouts.neobank()[0])[0].content
    assert column_of(neo, "CHF 87.35") == "Money out"
    card = pdf_import.read_pages(unseen_layouts.creditcard()[0])[0].content
    assert column_of(card, "EUR 45.00") == "Original" and column_of(card, "900.00 CR") == "CHF"


def test_reader_keeps_amounts_in_running_text_as_text():
    page = pdf_import.read_pages(statements.wise()[0])[0].content
    assert column_of(page, "Converted 200.00 CHF to 212.40 EUR") == "Description"
    assert column_of(page, "-200.00") == "Outgoing"


def test_reader_keeps_spaced_thousands_as_one_amount():
    page = pdf_import.read_pages(statements.postfinance_en_daily()[0])[0]
    assert column_of(page.content, "7 450.00") == "Credit" and column_of(page.content, "15 086.76") == "Balance"


@pytest.mark.parametrize("fn,bank", [(statements.postfinance, "PostFinance"), (statements.swisscard, "Swisscard"),
                                     (statements.wise, "Wise"), (statements.postfinance_en_daily, "PostFinance")])
def test_correct_answers_pass_all_checks(fn, bank):
    r = _check(fn, bank)
    assert r["account"].startswith(bank)


def test_credit_card_balance_check_uses_amount_owed():
    r = _check(statements.swisscard, "Swisscard")
    assert r["liability"] is True


def test_rows_the_pdf_does_not_contain_are_dropped(fake_parser):
    def invent(obj):
        obj["transactions"].append({"date": "2026-09-30", "description": "INVENTED", "money_in": None,
                                    "money_out": 999.99, "balance": None, "currency": None})
        obj["transactions"][0]["balance"] = 123456.78  # a balance that isn't printed
        return obj
    fake_parser.override = invent
    r = pdf_import.parse_pdf(statements.postfinance()[0], S)
    assert not any(t["description"] == "INVENTED" for t in r["transactions"])
    assert any("isn't on the statement" in w for w in r["warnings"])
    assert r["transactions"][0]["balance"] is None
    assert r["balance_check"] == "ok"


def test_merged_rows_are_caught_by_the_checks(fake_parser):
    def merge(obj):  # the real model's typical mistake: two rows become one with in AND out
        a, b = obj["transactions"][0], obj["transactions"][1]
        a["money_out"], a["description"] = b["money_out"], a["description"] + " " + b["description"]
        del obj["transactions"][1]
        return obj
    fake_parser.override = merge
    r = pdf_import.parse_pdf(statements.postfinance()[0], S)
    assert r["balance_check"] == "diff"


def test_a_minus_sign_on_money_out_is_still_money_out(fake_parser):
    def signed(obj):  # the real model sometimes copies the printed sign: "money_out": -23.40
        for t in obj["transactions"]:
            if t["money_out"]:
                t["money_out"] = -t["money_out"]
        return obj
    fake_parser.override = signed
    _check(statements.postfinance, "PostFinance")


def test_missing_row_is_detected():
    data, _ = statements.postfinance(drop=4)
    r = pdf_import.parse_pdf(data, S)
    assert r["balance_check"] == "diff" and r["balance_diff"] == pytest.approx(95.20)


def test_a_cut_off_answer_is_an_error(fake_parser):
    # One call for the whole statement: if it is cut off there is no partial result to keep.
    def cut_off(obj):
        raise llm.LLMError("The local model's answer was cut off", "cut_off")
    fake_parser.override = cut_off
    with pytest.raises(llm.LLMError):
        pdf_import.parse_pdf(statements.wise()[0], S)


def test_invalid_json_is_an_error(fake_parser, monkeypatch):
    monkeypatch.setattr(pdf_import, "llm_statement", lambda settings, markdown, n: "not json at all")
    with pytest.raises(llm.LLMError, match="invalid JSON"):
        pdf_import.parse_pdf(statements.postfinance()[0], S)


def test_a_statement_too_long_to_fit_the_context_is_refused(fake_parser, monkeypatch):
    monkeypatch.setattr(pdf_import, "MAX_CONTENT_CHARS", 10)  # anything real is longer
    with pytest.raises(pdf_import.ReadError, match="too long"):
        pdf_import.parse_pdf(statements.postfinance()[0], S)


def test_ollama_down_is_an_error(fake_parser):
    def down(obj):
        raise llm.LLMError("Local LLM not reachable at http://127.0.0.1:11434", "unreachable")
    fake_parser.override = down
    with pytest.raises(llm.LLMError):
        pdf_import.parse_pdf(statements.postfinance()[0], S)


def test_dates_are_normalized_and_carried(fake_parser):
    def odd_dates(obj):
        obj["transactions"][0]["date"] = "01.09.2026"
        obj["transactions"][1]["date"] = ""  # no date -> previous row's date
        return obj
    fake_parser.override = odd_dates
    r = pdf_import.parse_pdf(statements.postfinance()[0], S)
    assert [t["date"] for t in r["transactions"][:2]] == ["2026-09-01", "2026-09-01"]


def test_scanned_pdf_without_text_is_rejected():
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.rect(100, 100, 300, 300, fill=1)
    c.save()
    with pytest.raises(ValueError, match="scanned image"):
        pdf_import.parse_pdf(buf.getvalue(), S)


def test_progress_is_reported():
    seen = []
    pdf_import.parse_pdf(statements.wise()[0], S, progress=lambda page, pages, stage: seen.append(stage))
    assert seen == ["Reading the statement…", "The AI is reading the statement…"]


def test_reader_report_and_redaction(tmp_path):
    import read_pdf
    f = tmp_path / "s.pdf"
    f.write_bytes(statements.postfinance()[0])
    full, red = io.StringIO(), io.StringIO()
    read_pdf.run(str(f), redact_mode=False, out=full, settings=S)
    read_pdf.run(str(f), redact_mode=True, out=red, settings=S)
    assert "what the AI was shown" in full.getvalue() and "raw JSON" in full.getvalue()
    assert "MIGROS" in full.getvalue() and "7450" in full.getvalue().replace("'", "")
    text = red.getvalue()
    for secret in ["MIGROS", "ACME", "ANNA", "7'450", "7450", "6789", "4'500"]:
        assert secret.lower() not in text.lower(), secret
    assert "money_in" in text and "balance check: ok" in text  # structure stays readable


# ---------------------------------------------------------------- FEATURE_FLAG_MULTIMODAL: the AI reads page images

@pytest.fixture
def multimodal(monkeypatch):
    """Flag on, and the Markdown step must not run at all."""
    import pdf_pages
    monkeypatch.setenv("FEATURE_FLAG_MULTIMODAL", "1")
    monkeypatch.delenv("LOCAL_ACCOUNTANT_MULTIMODAL_MODEL", raising=False)

    def no_markdown(*a, **k):
        raise AssertionError("the Markdown step ran with FEATURE_FLAG_MULTIMODAL on")
    monkeypatch.setattr(pdf_pages.pymupdf4llm, "to_markdown", no_markdown)


@pytest.mark.parametrize("fn,bank", [(statements.postfinance, "PostFinance"), (statements.swisscard, "Swisscard"),
                                     (statements.wise, "Wise"), (statements.postfinance_en_daily, "PostFinance")])
def test_multimodal_correct_answers_pass_all_checks(multimodal, fake_parser, fn, bank):
    r = _check(fn, bank)
    assert r["account"].startswith(bank)
    assert fake_parser.calls == 1  # the whole statement in one call
    assert fake_parser.images and all(png.startswith(b"\x89PNG\r\n") for png in fake_parser.images)


def test_multimodal_sends_one_image_per_page(multimodal, fake_parser):
    import pymupdf
    data = statements.postfinance()[0]
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        pages = doc.page_count
    pdf_import.parse_pdf(data, S)
    assert len(fake_parser.images) == pages


def test_multimodal_checks_still_use_the_text_layer(multimodal, fake_parser):
    def invent(obj):  # an amount read off the image that the PDF doesn't print
        obj["transactions"].append({"date": "2026-09-30", "description": "INVENTED", "money_in": None,
                                    "money_out": 999.99, "balance": None, "currency": None})
        return obj
    fake_parser.override = invent
    r = pdf_import.parse_pdf(statements.postfinance()[0], S)
    assert not any(t["description"] == "INVENTED" for t in r["transactions"])
    assert any("isn't on the statement" in w for w in r["warnings"]) and r["balance_check"] == "ok"


def test_multimodal_trace_says_what_the_ai_was_shown(multimodal, fake_parser):
    trace = []
    pdf_import.parse_pdf(statements.postfinance()[0], S, trace=trace)
    assert len(trace) == 1 and trace[0]["answer"]
    assert "----- PAGE 1 ----- (an image, " in trace[0]["content"] and "glm-ocr" in trace[0]["content"]
    assert "MIGROS" not in trace[0]["content"]  # no Markdown was made


def test_multimodal_progress_is_reported(multimodal):
    seen = []
    pdf_import.parse_pdf(statements.wise()[0], S, progress=lambda page, pages, stage: seen.append(stage))
    assert seen == ["Reading the statement…", "The AI is reading the statement…"]


def test_multimodal_still_rejects_a_scan(multimodal):
    # the checks need the PDF's text layer, which a scan doesn't have
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.rect(100, 100, 300, 300, fill=1)
    c.save()
    with pytest.raises(ValueError, match="scanned image"):
        pdf_import.parse_pdf(buf.getvalue(), S)


def test_multimodal_refuses_a_statement_too_long_to_fit(multimodal, monkeypatch):
    monkeypatch.setattr(pdf_import, "MAX_IMAGE_TOKENS", 100)  # not even one page fits
    with pytest.raises(pdf_import.ReadError, match="too long"):
        pdf_import.parse_pdf(statements.postfinance()[0], S)


A4 = (595.0, 842.0)


def test_pages_are_rendered_as_sharp_as_the_context_allows():
    assert pdf_import.image_dpi([A4]) == pdf_import.IMAGE_MAX_DPI
    five = pdf_import.image_dpi([A4] * 5)
    assert pdf_import.IMAGE_MIN_DPI <= five < pdf_import.IMAGE_MAX_DPI
    with pytest.raises(pdf_import.ReadError, match=r"too long .*12 pages; about 5 A4 pages fit"):
        pdf_import.image_dpi([A4] * 12)


def test_rendered_pages_fit_the_token_estimate():
    """The estimate must not undercount: the real images may not have more pixels than it assumed."""
    import math
    seen = []

    def dpi(sizes):
        seen.extend(sizes)
        return pdf_import.image_dpi(sizes)
    pages = pdf_import.read_page_images(statements.postfinance()[0], dpi)
    estimate = sum(pdf_import.image_tokens(math.ceil(w * pages[0].dpi / 72), math.ceil(h * pages[0].dpi / 72))
                   for w, h in seen)
    assert sum(pdf_import.image_tokens(p.width, p.height) for p in pages) <= estimate <= pdf_import.MAX_IMAGE_TOKENS
    assert "7'450.00" in pages[0].text  # the text layer comes along for the checks


def test_multimodal_request(multimodal, fake_parser, monkeypatch):
    import base64
    sent = {}

    def chat(settings, messages, schema=None, timeout=600, model=None, options=None):
        sent.update(messages=messages, schema=schema, model=model, options=options)
        return "{}"
    monkeypatch.setattr(llm, "chat", chat)
    fake_parser.real_llm_statement_images(S, [b"\x89PNG page 1", b"\x89PNG page 2"])
    (message,) = sent["messages"]
    assert [base64.b64decode(i) for i in message["images"]] == [b"\x89PNG page 1", b"\x89PNG page 2"]
    assert message["content"].startswith(pdf_import.IMAGE_INSTRUCTIONS) and "2 pages, one image per page" in message["content"]
    assert "Markdown" not in message["content"]
    assert sent["model"] == "glm-ocr" and sent["schema"] == pdf_import.SCHEMA
    assert sent["options"]["num_ctx"] == llm.SERVER_NUM_CTX

    monkeypatch.setenv("LOCAL_ACCOUNTANT_MULTIMODAL_MODEL", "qwen3-vl:8b")
    fake_parser.real_llm_statement_images(S, [b"\x89PNG page 1"])
    assert sent["model"] == "qwen3-vl:8b" and "pages, one image per page" not in sent["messages"][0]["content"]


@pytest.mark.parametrize("flag,on", [("1", True), ("true", True), ("on", True), ("", False), ("0", False)])
def test_reader_model_follows_the_flag(monkeypatch, flag, on):
    monkeypatch.setenv("FEATURE_FLAG_MULTIMODAL", flag)
    monkeypatch.delenv("LOCAL_ACCOUNTANT_MULTIMODAL_MODEL", raising=False)
    assert pdf_import.multimodal() is on
    assert pdf_import.reader_model({"parser_model": "qwen3:14b"}) == ("glm-ocr" if on else "qwen3:14b")


def test_reader_report_in_multimodal_mode(multimodal, tmp_path):
    import read_pdf
    f = tmp_path / "s.pdf"
    f.write_bytes(statements.postfinance()[0])
    out = io.StringIO()
    assert read_pdf.run(str(f), out=out, settings=S) == 0
    text = out.getvalue()
    assert "reader model: glm-ocr  (multimodal" in text and "(an image, " in text and "balance check: ok" in text
