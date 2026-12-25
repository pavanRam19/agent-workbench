"""Deterministic shingle evidence and MinHash candidate sketches."""

import re
import unicodedata

from datasketch import MinHash  # pyright: ignore[reportMissingTypeStubs]


def normalize(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).lower().split())


def shingles(text: str) -> set[str]:
    words = re.findall(r"\w+", normalize(text))
    return {" ".join(words[i : i + 5]) for i in range(max(0, len(words) - 4))}


def sketch(text: str) -> MinHash | None:
    """128 seeded permutations; empty sketches cannot imply duplicate membership."""
    values = shingles(text)
    if not values:
        return None
    result = MinHash(num_perm=128, seed=1)
    for value in sorted(values):
        result.update(value.encode("utf-8"))  # pyright: ignore[reportUnknownMemberType]
    return result


def similarity(left: str, right: str) -> float:
    """Direct Jaccard verifies keeper membership; approximate chains cannot authorize drops."""
    a, b = shingles(left), shingles(right)
    return len(a & b) / len(a | b) if a and b else 0.0
