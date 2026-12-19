"""PDF -> pages for the local AI: each page as Markdown or as an image, plus the PDF's own text layer
for the checks.

The only module that knows the PDF library, so replacing the library is a change to this file alone.
PyMuPDF4LLM (AGPL-3.0) does the Markdown: tables become Markdown tables, so every amount stays under its
column header. Its layout model runs on this computer, in ONNX Runtime, whose telemetry is switched
off below: by default it sends usage events to Microsoft (mobile.events.data.microsoft.com).
For a multimodal model (FEATURE_FLAG_MULTIMODAL), PyMuPDF renders each page to a PNG instead.
"""
from __future__ import annotations

import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

os.environ["ORT_DISABLE_TELEMETRY"] = "1"  # before ONNX Runtime loads (pymupdf4llm imports it)

import pymupdf  # noqa: E402
import pymupdf4llm  # noqa: E402  # pyright: ignore[reportMissingTypeStubs]

from domain import ReadError

# How a page is shown to the AI (for its instructions)
FORMAT = "as Markdown: tables are Markdown tables, so each amount is in the column of its header"
IMAGE_FORMAT = "as one image per page: each amount belongs to the column whose header is above it"


@dataclass(frozen=True)
class Page:
    """One PDF page: the text shown to the AI and the PDF's own text layer."""
    number: int
    content: str
    text: str


@dataclass(frozen=True)
class PageImage:
    """One PDF page rendered for a multimodal AI, and the PDF's own text layer."""
    number: int
    png: bytes
    width: int   # pixels
    height: int
    dpi: int
    text: str


Size = tuple[float, float]
"""A page's width and height in points (1/72 inch)."""


def _texts(pdf: Any) -> list[str]:
    texts = [str(page.get_text()) for page in pdf]
    if not any(t.strip() for t in texts):
        raise ReadError("This PDF is a scanned image. Scanned statements can't be read yet.")
    return texts


def read_pages(data: bytes) -> list[Page]:
    """PDF bytes -> [Page]. A PDF without a text layer (a scan) raises ReadError."""
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        pdf: Any = doc  # PyMuPDF and PyMuPDF4LLM have only partial type hints
        texts = _texts(pdf)
        chunks: Any = pymupdf4llm.to_markdown(  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
            pdf, page_chunks=True, use_ocr=False, show_progress=False)
    return [Page(i + 1, str(c["text"]), text) for i, (c, text) in enumerate(zip(chunks, texts))]


def read_page_images(data: bytes, dpi: Callable[[Sequence[Size]], int]) -> list[PageImage]:
    """PDF bytes -> [PageImage], every page rendered at dpi(the pages' sizes), which may refuse with ReadError.

    The text layer is still needed for the checks, so a scan raises ReadError here too.
    """
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        pdf: Any = doc
        texts = _texts(pdf)
        d = dpi([(float(p.rect.width), float(p.rect.height)) for p in pdf])
        out: list[PageImage] = []
        for i, (page, text) in enumerate(zip(pdf, texts)):
            pix: Any = page.get_pixmap(dpi=d, alpha=False)
            out.append(PageImage(i + 1, bytes(pix.tobytes("png")), int(pix.width), int(pix.height), d, text))
    return out
