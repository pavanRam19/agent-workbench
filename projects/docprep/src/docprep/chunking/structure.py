"""Contiguous source slicing with hard token bounds and atomic placeholders."""

import hashlib
import os
import re
import tempfile
from functools import lru_cache
from pathlib import Path

import tiktoken

from docprep.config import ChunkPreset
from docprep.models import Span


@lru_cache(maxsize=1)
def encoder() -> tiktoken.Encoding:
    """Require a local cl100k_base cache: never download tokenizer data implicitly."""
    cache = Path(
        os.getenv(
            "TIKTOKEN_CACHE_DIR",
            os.getenv("DATA_GYM_CACHE_DIR", str(Path(tempfile.gettempdir()) / "data-gym-cache")),
        )
    )
    cached = cache / "9b5ad71b2ce5302211f9c61530b329a4922fc6a4"
    if not cached.is_file():
        raise ValueError("missing offline cl100k_base cache; provision tokenizer before running")
    if hashlib.sha256(cached.read_bytes()).hexdigest() != (
        "223921b76ee99bde995b7ff738513eef100fb51d18c93597a113bcffe865b2a7"
    ):
        raise ValueError("invalid offline cl100k_base cache; no implicit repair/download")
    return tiktoken.get_encoding("cl100k_base")


def token_count(text: str) -> int:
    return len(encoder().encode(text, disallowed_special=()))


def boundaries(text: str, policy: ChunkPreset, blocks: list[Span] | None = None) -> list[Span]:
    """Prefer block/paragraph/line/word ends; binary fallback covers unbroken Unicode."""
    if not text.strip():
        return []
    maximum = policy.target_tokens + policy.overlap_tokens
    protected = [
        (m.start(), m.end()) for m in re.finditer(r"\[(?:EMAIL|PHONE|CARD|SECRET)\]", text)
    ]
    if any(token_count(text[a:b]) > maximum for a, b in protected):
        raise ValueError("placeholder exceeds chunk budget")
    structural = [s.end for s in blocks or []]
    natural = [m.end() for m in re.finditer(r"\n\n|\n|[.!?]\s+|\s+", text)]
    ends = sorted(set(structural + natural + [len(text)]))
    result: list[Span] = []
    start = 0
    while start < len(text):
        while start < len(text) and text[start].isspace():
            start += 1
        if start >= len(text):
            break
        lo, hi = start + 1, len(text)
        best = start
        while lo <= hi:
            mid = (lo + hi) // 2
            if token_count(text[start:mid]) <= policy.target_tokens:
                best, lo = mid, mid + 1
            else:
                hi = mid - 1
        if best == start:
            raise ValueError("single character exceeds chunk budget")
        candidates = [e for e in ends if start < e <= best]
        end = max(candidates) if candidates else best
        # Retain intact identified blocks whenever they fit the hard limit.
        containing = [
            s
            for s in blocks or []
            if s.start <= start < s.end and token_count(text[start : s.end]) <= maximum
        ]
        if containing:
            end = max(end, containing[0].end)
        for a, b in protected:
            if a < end < b:
                end = b if token_count(text[start:b]) <= maximum else a
        if end <= start:
            raise ValueError("indivisible text exceeds chunk budget")
        while end > start and text[end - 1].isspace():
            end -= 1
        result.append(Span(start=start, end=end))
        if end >= len(text) or not text[end:].strip():
            break
        next_start = end
        if policy.overlap_tokens:
            lo, hi = start + 1, end
            while lo <= hi:
                mid = (lo + hi) // 2
                if token_count(text[mid:end]) <= policy.overlap_tokens:
                    next_start, hi = mid, mid - 1
                else:
                    lo = mid + 1
            for a, b in protected:
                if a < next_start < b:
                    next_start = b
        start = max(start + 1, next_start)
    return result
