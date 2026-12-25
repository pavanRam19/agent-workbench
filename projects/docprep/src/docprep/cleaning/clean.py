"""Conservative whitespace/boilerplate cleaning with composed evidence."""

import re

from docprep.cleaning.edits import Edit, MappedText
from docprep.parsing.base import Parsed


def clean(parsed: Parsed) -> MappedText:
    """Remove marked boilerplate; preserve fenced-code indentation and line structure."""
    edits: list[Edit] = []
    for block in parsed.blocks:
        if block.boilerplate:
            edits.append(Edit(block.span.start, block.span.end, "", "boilerplate"))
    mapped = MappedText.original(parsed.text).apply(edits)
    # Do not globally collapse whitespace: code and Markdown depend on it.
    normalizations = [
        Edit(m.start(), m.end(), "\n", "newline") for m in re.finditer(r"\r\n?", mapped.text)
    ]
    return mapped.apply(normalizations)
