"""Parser contracts: Unicode offsets and PDF top-left point evidence."""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from docprep.models import Rect, Span

if TYPE_CHECKING:
    from docprep.config import Thresholds


@dataclass(frozen=True)
class Block:
    """Contiguous extracted block, with contextual headings (not inserted text)."""

    span: Span
    kind: str = "paragraph"
    heading_path: list[str] = field(default_factory=list)
    rectangle: Rect | None = None
    boilerplate: bool = False


@dataclass(frozen=True)
class Parsed:
    """Exact coordinate source and honest quality observations."""

    text: str
    blocks: list[Block]
    parser: str
    observations: list[str] = field(default_factory=list)
    pages: int = 0
    quality: float = 1.0
    replacement_ratio: float = field(init=False)
    alpha_word_ratio: float = field(init=False)
    comparisons: list[dict[str, float | str | bool]] = field(default_factory=list)

    def __post_init__(self) -> None:
        words = self.text.split()
        object.__setattr__(
            self, "replacement_ratio", self.text.count("\ufffd") / max(1, len(self.text))
        )
        object.__setattr__(
            self,
            "alpha_word_ratio",
            sum(any(c.isalpha() for c in w) for w in words) / max(1, len(words)),
        )

    def quality_issues(self, thresholds: "Thresholds") -> list[str]:
        """Apply configured strict replacement and alphabetic boundaries to retained metrics."""
        issues: list[str] = []
        if self.replacement_ratio > thresholds.replacement_ratio:
            issues.append("replacement_characters")
        if self.alpha_word_ratio < thresholds.alpha_word_ratio:
            issues.append("low_alphabetic_ratio")
        return issues


def quality(text: str) -> float:
    """Estimate extraction quality; not a semantic correctness guarantee."""
    words = text.split()
    if not words:
        return 0.0
    alpha = sum(any(ch.isalpha() for ch in word) for word in words) / len(words)
    replacements = text.count("\ufffd") / max(1, len(text))
    return max(0.0, min(1.0, alpha * (1 - replacements)))
