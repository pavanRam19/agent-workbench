"""Two positioned text-PDF parsers; no OCR, synthetic text or model downloads."""

from dataclasses import replace
from io import BytesIO
from pathlib import Path
from typing import Any, cast

import pdfplumber
import pypdfium2  # pyright: ignore[reportMissingTypeStubs]

from docprep.models import Rect, Span
from docprep.parsing.base import Block, Parsed, quality


def parse_pdf(
    path: Path | bytes, parser: str = "pdfplumber", scanned_chars_per_page: int = 50
) -> Parsed:
    """Extract words/chars with PDF-point boxes, ordered by column then vertical position."""
    parts: list[str] = []
    blocks: list[Block] = []
    observations: list[str] = []
    offset = 0
    pages = 0
    heights: dict[int, float] = {}

    def append(text: str, rect: Rect, suffix: str = " ") -> None:
        nonlocal offset
        if not text:
            return
        value = text + suffix
        parts.append(value)
        blocks.append(Block(Span(start=offset, end=offset + len(value)), rectangle=rect))
        offset += len(value)

    if parser == "pdfplumber":
        with pdfplumber.open(BytesIO(path) if isinstance(path, bytes) else path) as pdf:
            pages = len(pdf.pages)
            for number, page in enumerate(pdf.pages, 1):
                heights[number] = float(page.height)
                words = page.extract_words()
                left = [w for w in words if float(w["x0"]) < float(page.width) / 2]
                right = [w for w in words if float(w["x0"]) >= float(page.width) / 2]
                # A substantial empty central gutter is evidence, unlike a long single line.
                columns = bool(
                    left
                    and right
                    and max(float(w["x1"]) for w in left) < float(page.width) / 2 - 8
                    and min(float(w["x0"]) for w in right) > float(page.width) / 2 + 8
                )
                if columns:
                    observations.append("columns_detected")
                groups = [left, right] if columns else [words]
                for group in groups:
                    for word in sorted(
                        group, key=lambda w: (round(float(w["top"]) / 3), float(w["x0"]))
                    ):
                        append(
                            str(word["text"]),
                            Rect(
                                page=number,
                                x0=float(word["x0"]),
                                y0=float(word["top"]),
                                x1=float(word["x1"]),
                                y1=float(word["bottom"]),
                            ),
                        )
    elif parser == "pdfium":
        # The library lacks complete typing; restrict Any to this native I/O boundary.
        pdf = cast(Any, pypdfium2).PdfDocument(path if isinstance(path, bytes) else str(path))
        try:
            pages = len(pdf)
            for number in range(pages):
                page = pdf[number]
                textpage = page.get_textpage()
                try:
                    height = float(page.get_height())
                    heights[number + 1] = height
                    for index in range(textpage.count_chars()):
                        value = str(textpage.get_text_range(index, 1))
                        x0, y0, x1, y1 = textpage.get_charbox(index)
                        if x1 > x0 and y1 > y0 and value.strip():
                            append(
                                value,
                                Rect(page=number + 1, x0=x0, x1=x1, y0=height - y1, y1=height - y0),
                                "",
                            )
                        elif value:
                            parts.append(value)
                            offset += len(value)
                finally:
                    textpage.close()
                    page.close()
        finally:
            pdf.close()
    else:
        raise ValueError("parser must be pdfplumber or pdfium")
    text = "".join(parts)
    marginal: dict[tuple[str, int, int], set[int]] = {}
    for block in blocks:
        rect = block.rectangle
        if rect and (rect.y0 < 50 or rect.y1 > heights[rect.page] - 50):
            key = (text[block.span.start : block.span.end].strip(), round(rect.x0), round(rect.y0))
            marginal.setdefault(key, set()).add(rect.page)
    marked: list[Block] = []
    for block in blocks:
        rect = block.rectangle
        key = (
            (text[block.span.start : block.span.end].strip(), round(rect.x0), round(rect.y0))
            if rect
            else None
        )
        marked.append(replace(block, boilerplate=bool(key and len(marginal.get(key, set())) > 1)))
    blocks = marked
    if len(text.strip()) / max(1, pages) < scanned_chars_per_page:
        observations.append("needs_ocr")
    return Parsed(text, blocks, parser, sorted(set(observations)), pages, quality(text))
