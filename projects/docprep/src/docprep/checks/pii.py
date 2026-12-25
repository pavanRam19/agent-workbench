"""Deterministic PII/secret redaction shared by precheck previews and persisted output."""

import re

from docprep.cleaning.edits import Edit, MappedText

_EMAIL = re.compile(r"(?<![\w.])[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}")
_SECRET = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{16,}|(?:ghp_|AKIA)[A-Za-z0-9]{16,})\b"
    r"|(?i:(?:api[_ -]?key|password|secret)\s*[:=]\s*)[\"']?([A-Za-z0-9_/-]{8,})"
)
# Match standalone numeric PANs, not a numeric prefix of a hash/UUID identifier.
_CARD = re.compile(r"(?<![\w.])(?:\d[ -]?){12,18}\d(?!\w)")
_NUMBER = re.compile(r"(?<!\w)\+?\d[\d ()-]{6,}\d(?!\w)")
_DATE_VERSION = re.compile(r"^\d{4}-\d{2}-\d{2}$|^\d+(?:\.\d+){1,3}$")


def luhn(value: str) -> bool:
    """Reject card-like numbers without a valid checksum, including all-zero strings."""
    digits = [int(c) for c in value if c.isdigit()]
    if not 13 <= len(digits) <= 19 or not any(digits):
        return False
    return (
        sum(
            (d * 2 - 9 if d * 2 > 9 else d * 2) if i % 2 else d
            for i, d in enumerate(reversed(digits))
        )
        % 10
        == 0
    )


def detections(text: str, secrets: tuple[str, ...] = ()) -> list[Edit]:
    """Select disjoint detections by secret/card/email/phone precedence."""
    candidates: list[tuple[int, Edit]] = []
    for value in secrets:
        if value:
            candidates.extend(
                (0, Edit(m.start(), m.end(), "[SECRET]", "secret"))
                for m in re.finditer(re.escape(value), text)
            )
    candidates.extend(
        (0, Edit(m.start(), m.end(), "[SECRET]", "secret")) for m in _SECRET.finditer(text)
    )
    candidates.extend(
        (2, Edit(m.start(), m.end(), "[EMAIL]", "pii_email")) for m in _EMAIL.finditer(text)
    )
    for match in _CARD.finditer(text):
        if luhn(match.group()):
            candidates.append((1, Edit(match.start(), match.end(), "[CARD]", "pii_card")))
    for match in _NUMBER.finditer(text):
        value = match.group().strip()
        if _DATE_VERSION.fullmatch(value):
            continue
        digits = re.sub(r"\D", "", value)
        if luhn(value):
            candidates.append((1, Edit(match.start(), match.end(), "[CARD]", "pii_card")))
        elif 7 <= len(digits) <= 15:
            candidates.append((3, Edit(match.start(), match.end(), "[PHONE]", "pii_phone")))
    chosen: list[Edit] = []
    for _, edit in sorted(candidates, key=lambda pair: (pair[0], -(pair[1].end - pair[1].start))):
        if not any(edit.start < other.end and other.start < edit.end for other in chosen):
            chosen.append(edit)
    return sorted(chosen, key=lambda edit: edit.start)


def sanitize(text: str, secrets: tuple[str, ...] = ()) -> str:
    """Remove configured opaque credentials too; provider reasoning must be discarded upstream."""
    return MappedText.original(text).apply(detections(text, secrets)).text


def redact(mapped: MappedText, secrets: tuple[str, ...] = ()) -> tuple[MappedText, list[Edit]]:
    """Compose redaction evidence while never storing removed sensitive values."""
    edits = detections(mapped.text, secrets)
    return mapped.apply(edits), edits
