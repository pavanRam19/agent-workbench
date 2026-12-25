"""Exact clean-to-extracted maps. Each replacement maps to its whole source span."""

from dataclasses import dataclass, field

from docprep.errors import ProvenanceError
from docprep.models import Span


@dataclass(frozen=True)
class Edit:
    """Half-open current-text coordinates and safe replacement/reason, never removed text."""

    start: int
    end: int
    replacement: str
    reason: str


@dataclass
class MappedText:
    """Local Unicode text/map plus replayable edits for integrity validation."""

    text: str
    extracted: str
    mapping: list[tuple[int, int]]
    history: list[list[Edit]] = field(default_factory=list)

    @classmethod
    def original(cls, text: str) -> "MappedText":
        return cls(text, text, [(i, i + 1) for i in range(len(text))])

    def apply(self, edits: list[Edit]) -> "MappedText":
        """Compose disjoint edits without assuming output length equals source length."""
        ordered = sorted(edits, key=lambda e: (e.start, e.end))
        previous = 0
        parts: list[str] = []
        positions: list[tuple[int, int]] = []
        for edit in ordered:
            if edit.start < previous or edit.end <= edit.start or edit.end > len(self.text):
                raise ValueError("edits must be nonoverlapping in current text bounds")
            parts.append(self.text[previous : edit.start])
            positions.extend(self.mapping[previous : edit.start])
            evidence = self.mapping[edit.start : edit.end]
            whole = (min(s for s, _ in evidence), max(e for _, e in evidence))
            parts.append(edit.replacement)
            positions.extend([whole] * len(edit.replacement))
            previous = edit.end
        parts.append(self.text[previous:])
        positions.extend(self.mapping[previous:])
        return MappedText("".join(parts), self.extracted, positions, [*self.history, ordered])

    def source_spans(self, start: int, end: int) -> list[Span]:
        """Return merged real evidence intervals; deleted gaps are not invented coverage."""
        if not 0 <= start < end <= len(self.text):
            raise ProvenanceError("invalid_clean_bounds")
        intervals = sorted(set(self.mapping[start:end]))
        merged: list[tuple[int, int]] = []
        for left, right in intervals:
            if merged and left <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(right, merged[-1][1]))
            else:
                merged.append((left, right))
        return [Span(start=s, end=e) for s, e in merged]

    def validate(self) -> None:
        """Replay local edit history; map tampering is fatal even when text slices match."""
        replay = MappedText.original(self.extracted)
        for edits in self.history:
            replay = replay.apply(edits)
        if replay.text != self.text or replay.mapping != self.mapping:
            raise ProvenanceError("invalid_offset_map")
