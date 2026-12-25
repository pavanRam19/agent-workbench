"""Structured visible HTML; inline adjacency and pre/code whitespace stay meaningful."""

import re

from bs4 import BeautifulSoup
from bs4.element import Comment, NavigableString, Tag

from docprep.models import Span
from docprep.parsing.base import Block, Parsed, quality
from docprep.parsing.text import decode


def parse_html(data: bytes) -> Parsed:
    """Extract visible blocks with exact output offsets, no inline-node synthetic newlines."""
    decoded, repaired = decode(data)
    soup = BeautifulSoup(decoded, "html.parser")
    for node in soup.select("script, style, noscript, head, [hidden], [aria-hidden='true']"):
        node.decompose()
    for node in soup.select("[style]"):
        style = str(node.get("style", "")).replace(" ", "").lower()
        if "display:none" in style or "visibility:hidden" in style:
            node.decompose()
    text = ""
    blocks: list[Block] = []
    headings: list[str] = []
    leaves = {
        "p",
        "pre",
        "li",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "nav",
        "footer",
        "header",
        "aside",
        "table",
    }

    def render(node: Tag, preserve: bool = False) -> str:
        """Render descendants without inventing inline separators or flattening br/code."""
        fragments: list[tuple[str, bool]] = []

        def visit(child: Tag | NavigableString, protected: bool) -> None:
            if isinstance(child, Comment):
                return
            if isinstance(child, NavigableString):
                value = str(child) if protected else re.sub(r"\s+", " ", str(child))
                if fragments and not protected and not fragments[-1][1]:
                    previous = fragments.pop()[0]
                    value = previous + (value.lstrip(" ") if previous.endswith(" ") else value)
                fragments.append((value, protected))
            elif child.name == "br":
                fragments.append(("\n", True))
            else:
                for descendant in child.children:
                    if isinstance(descendant, (Tag, NavigableString)):
                        visit(descendant, protected or child.name in ("pre", "code"))

        visit(node, preserve)
        if fragments and not fragments[0][1]:
            fragments[0] = (fragments[0][0].lstrip(" "), False)
        if fragments and not fragments[-1][1]:
            fragments[-1] = (fragments[-1][0].rstrip(" "), False)
        return "".join(value for value, _ in fragments)

    def append(value: str, kind: str, boilerplate: bool = False, block: bool = True) -> None:
        nonlocal text
        if not value:
            return
        if block and text and not text.endswith("\n"):
            text += "\n"
        start = len(text)
        text += value
        if block and not text.endswith("\n"):
            text += "\n"
        blocks.append(
            Block(Span(start=start, end=len(text)), kind, headings.copy(), boilerplate=boilerplate)
        )

    def walk(node: Tag | NavigableString) -> None:
        nonlocal headings
        if isinstance(node, Comment):
            return
        if isinstance(node, NavigableString):
            value = re.sub(r"\s+", " ", str(node))
            if value.strip():
                append(value, "paragraph", block=False)
            return
        if node.name == "br":
            append("\n", "paragraph", block=False)
        elif node.name == "code":
            append(render(node, preserve=True), "code", block=False)
        elif node.name in leaves:
            code = node.name == "pre"
            value = render(node, preserve=code)
            heading = node.name in {"h1", "h2", "h3", "h4", "h5", "h6"}
            if heading:
                headings = [*headings[: int(node.name[1]) - 1], value]
            append(
                value,
                "code" if code else "heading" if heading else "paragraph",
                node.name in {"nav", "footer", "header", "aside"},
            )
        else:
            for child in node.children:
                if isinstance(child, (Tag, NavigableString)):
                    walk(child)

    walk(soup)
    return Parsed(
        text, blocks, "html", ["encoding_repaired"] if repaired else [], quality=quality(text)
    )
