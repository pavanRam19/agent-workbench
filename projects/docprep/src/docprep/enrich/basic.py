"""Code-made metadata only; filesystem mtime and generated fields are never evidence."""

import datetime
import math
import re
from collections import Counter

from docprep.checks.pii import sanitize
from docprep.models import DocMeta
from docprep.parsing.base import quality


def metadata(text: str, source: str, secrets: tuple[str, ...] = ()) -> DocMeta:
    """Extract a title and valid ISO date from content/path without altering source text."""
    lines = [line.strip().lstrip("#").strip() for line in text.splitlines() if line.strip()]
    date: datetime.date | None = None
    for match in re.finditer(r"\b\d{4}-\d{2}-\d{2}\b", text + " " + source):
        try:
            candidate = datetime.date.fromisoformat(match.group())
        except ValueError:
            continue
        date = max(date, candidate) if date else candidate
    return DocMeta(
        title=sanitize(lines[0], secrets)[:160] if lines else None,
        date=date,
        source=sanitize(source, secrets),
        quality_score=quality(text),
    )


def keywords(texts: dict[str, str]) -> dict[str, list[str]]:
    """Small collection TF-IDF with deterministic tie breaking and clean keyword boundaries."""
    stop = {"the", "and", "for", "that", "this", "with", "from", "are", "was", "into"}
    counts = {
        key: Counter(w for w in re.findall(r"\b[a-z]{3,}\b", text.lower()) if w not in stop)
        for key, text in texts.items()
    }
    result: dict[str, list[str]] = {}
    for key, values in counts.items():
        weights = {
            word: count
            * (
                1
                + math.log(
                    (len(counts) + 1) / (1 + sum(word in other for other in counts.values()))
                )
            )
            for word, count in values.items()
        }
        result[key] = sorted(weights, key=lambda w: (-weights[w], w))[:8]
    return result
