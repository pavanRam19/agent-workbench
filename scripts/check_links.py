"""Check that relative links in tracked Markdown files resolve.

Scans Markdown under the given paths (default: the repository), skipping
dependency, build, and Git-ignored plan folders. External links (http, mailto)
and template-token paths are not checked. Heading anchors are checked against
GitHub-style slugs of the target file's headings.

Usage: python scripts/check_links.py [path ...]
"""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys


LINK = re.compile(r"(?<!!)\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)|!\[[^\]]*\]\(([^)\s]+)\)")
SKIP_DIRS = {".git", ".venv", "node_modules", "dist", "build", "plan", "__pycache__"}
FENCE = re.compile(r"^\s*(```|~~~)")


def slugify(heading: str) -> str:
    text = re.sub(r"[`*]|\[([^\]]*)\]\([^)]*\)", r"\1", heading.strip().lower())
    text = re.sub(r"[^\w\- ]", "", text)
    return text.replace(" ", "-")


def anchors(path: Path) -> set[str]:
    found: set[str] = set()
    in_fence = False
    for line in path.read_text(encoding="utf-8").splitlines():
        if FENCE.match(line):
            in_fence = not in_fence
        elif not in_fence and line.startswith("#"):
            found.add(slugify(line.lstrip("#")))
    return found


def iter_links(path: Path):
    in_fence = False
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if FENCE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        line = re.sub(r"`[^`]*`", "", line)
        for match in LINK.finditer(line):
            yield number, match.group(1) or match.group(2)


def check_file(path: Path) -> list[str]:
    errors = []
    for number, target in iter_links(path):
        if re.match(r"^[a-z][a-z0-9+.-]*:", target, re.I) or "__" in target:
            continue
        file_part, _, anchor = target.partition("#")
        destination = (path.parent / file_part).resolve() if file_part else path
        if not destination.exists():
            errors.append(f"{path}:{number}: missing target {target}")
            continue
        if anchor and destination.is_file() and destination.suffix == ".md":
            if anchor.lower() not in anchors(destination):
                errors.append(f"{path}:{number}: missing anchor #{anchor} in {file_part or path.name}")
    return errors


def markdown_files(paths: list[Path]):
    for base in paths:
        if base.is_file():
            yield base
            continue
        for path in sorted(base.rglob("*.md")):
            if not SKIP_DIRS.intersection(path.relative_to(base).parts):
                yield path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="*", type=Path)
    args = parser.parse_args(argv)
    root = Path(__file__).resolve().parents[1]
    paths = args.paths or [root]
    errors = [error for file in markdown_files(paths) for error in check_file(file)]
    for error in errors:
        print(error, file=sys.stderr)
    if errors:
        print(f"{len(errors)} broken link(s).", file=sys.stderr)
        return 1
    print("All relative links resolve.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
