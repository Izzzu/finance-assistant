"""PDF -> pages for the local AI: each page as Markdown, plus the PDF's own text layer for the checks.

The only module that knows the PDF library, so replacing the library is a change to this file alone.
PyMuPDF4LLM (AGPL-3.0) does the work: tables become Markdown tables, so every amount stays under its
column header. Its layout model runs on this computer, in ONNX Runtime, whose telemetry is switched
off below: by default it sends usage events to Microsoft (mobile.events.data.microsoft.com).
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

os.environ["ORT_DISABLE_TELEMETRY"] = "1"  # before ONNX Runtime loads (pymupdf4llm imports it)

import pymupdf  # noqa: E402
import pymupdf4llm  # noqa: E402  # pyright: ignore[reportMissingTypeStubs]

from domain import ReadError

# How a page is shown to the AI (for its instructions)
FORMAT = "as Markdown: tables are Markdown tables, so each amount is in the column of its header"


@dataclass(frozen=True)
class Page:
    """One PDF page: the text shown to the AI and the PDF's own text layer."""
    number: int
    content: str
    text: str


def read_pages(data: bytes) -> list[Page]:
    """PDF bytes -> [Page]. A PDF without a text layer (a scan) raises ReadError."""
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        pdf: Any = doc  # PyMuPDF and PyMuPDF4LLM have only partial type hints
        texts = [str(page.get_text()) for page in pdf]
        if not any(t.strip() for t in texts):
            raise ReadError("This PDF is a scanned image. Scanned statements can't be read yet.")
        chunks: Any = pymupdf4llm.to_markdown(  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
            pdf, page_chunks=True, use_ocr=False, show_progress=False)
    return [Page(i + 1, str(c["text"]), text) for i, (c, text) in enumerate(zip(chunks, texts))]
