"""Lossless text decoding and Markdown line/block structure."""

import re

from docprep.models import Span
from docprep.parsing.base import Block, Parsed, quality


def decode(data: bytes) -> tuple[str, bool]:
    """Prefer BOMs and UTF-8; Windows-1252 repairs common legacy text locally."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16"), True
    if data and len(data) % 2 == 0 and data.count(b"\x00") > len(data) // 5:
        even_nulls = data[::2].count(b"\x00")
        odd_nulls = data[1::2].count(b"\x00")
        return data.decode("utf-16-be" if even_nulls > odd_nulls else "utf-16-le"), True
    try:
        return data.decode("utf-8-sig"), data.startswith(b"\xef\xbb\xbf")
    except UnicodeDecodeError:
        try:
            return data.decode("cp1252"), True
        except UnicodeDecodeError:
            return data.decode("utf-8", errors="replace"), True


def parse_text(data: bytes, *, markdown: bool = False) -> Parsed:
    """Extract exact decoded text, tracking heading stacks and fenced-code blocks."""
    text, repaired = decode(data)
    blocks: list[Block] = []
    headings: list[str] = []
    offset = 0
    code_start: int | None = None
    for line in text.splitlines(keepends=True):
        end = offset + len(line)
        if markdown and line.lstrip().startswith(("```", "~~~")):
            if code_start is None:
                code_start = offset
            else:
                blocks.append(Block(Span(start=code_start, end=end), "code", headings.copy()))
                code_start = None
        elif code_start is None and line:
            match = re.match(r"^(#{1,6})\s+(.+?)\s*$", line) if markdown else None
            if match:
                depth = len(match[1])
                headings = [*headings[: depth - 1], match[2]]
            kind = (
                "heading" if match else ("list" if line.lstrip().startswith("- ") else "paragraph")
            )
            blocks.append(Block(Span(start=offset, end=end), kind, headings.copy()))
        offset = end
    if code_start is not None and code_start < len(text):
        blocks.append(Block(Span(start=code_start, end=len(text)), "code", headings.copy()))
    return Parsed(
        text,
        blocks,
        "markdown" if markdown else "text",
        ["encoding_repaired"] if repaired else [],
        quality=quality(text),
    )
