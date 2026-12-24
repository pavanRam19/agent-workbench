"""Create an independent project from a repository template.

Kinds: python (default), node, reference. Also writes the project's scoped
Copilot instructions to .github/instructions/<name>.instructions.md.
"""

from __future__ import annotations

import argparse
from datetime import date
import json
import keyword
from pathlib import Path
import re
import shutil
import sys


TOKEN_PATTERN = re.compile(r"__[A-Z][A-Z_]*__")
INSTRUCTIONS_TEMPLATE = "project.instructions.md"
TEMPLATES: dict[str, tuple[str, tuple[str, ...]]] = {
    "python": (
        "python-project",
        (
            "README.md",
            "project.json",
            "pyproject.toml",
            ".python-version",
            ".gitignore",
            "src/__PACKAGE_NAME__/__init__.py",
            "tests/README.md",
            "tests/conftest.py",
            "docs/README.md",
        ),
    ),
    "node": (
        "node-project",
        (
            "README.md",
            "project.json",
            "package.json",
            "tsconfig.json",
            "vitest.config.ts",
            ".gitignore",
            "src/index.ts",
            "tests/README.md",
            "tests/setup.ts",
            "docs/README.md",
        ),
    ),
    "reference": (
        "reference-project",
        (
            "README.md",
            "project.json",
            ".gitignore",
            "references/README.md",
            "prompts/README.md",
            "docs/README.md",
        ),
    ),
}
REQUIRED = {
    "python": ("pyproject.toml", "README.md", "project.json"),
    "node": ("package.json", "README.md", "project.json"),
    "reference": ("README.md", "project.json"),
}
JSON_FILES = {"project.json", "package.json"}


def _render(source: Path, replacements: dict[str, str]) -> str:
    content = source.read_text(encoding="utf-8")
    for token, value in replacements.items():
        if token == "__DISPLAY_NAME__" and (
            source.name == "pyproject.toml" or source.name in JSON_FILES
        ):
            # JSON escaping also yields a valid TOML basic string.
            value = json.dumps(value, ensure_ascii=False)[1:-1]
        content = content.replace(token, value)
    if TOKEN_PATTERN.search(content):
        raise ValueError(f"Unresolved template token in: {source}")
    return content


def create_project(
    root: Path,
    name: str,
    display_name: str | None = None,
    kind: str = "python",
    today: str | None = None,
) -> Path:
    if kind not in TEMPLATES:
        raise ValueError(f"Unknown project kind: {kind}. Choose from {', '.join(TEMPLATES)}.")
    if re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", name) is None:
        raise ValueError("Project name must be lowercase kebab-case, starting with a letter.")
    package = name.replace("-", "_")
    if kind == "python" and (not package.isidentifier() or keyword.iskeyword(package)):
        raise ValueError(f"Project name produces an invalid Python package: {package}")
    title = name if display_name is None else display_name
    if not title.strip() or any(ord(char) < 32 for char in title):
        raise ValueError("Display name must be nonempty and contain no control characters.")
    if TOKEN_PATTERN.search(title):
        raise ValueError("Display name must not contain template tokens.")

    projects = root / "projects"
    destination = projects / name
    if destination.exists() or destination.is_symlink():
        raise ValueError(f"Destination already exists: {destination}")
    if projects.exists():
        for existing in projects.iterdir():
            if existing.name.replace("-", "_").casefold() == package.casefold():
                raise ValueError(f"Project/package name collides with: {existing.name}")
            if kind == "python" and (
                (existing / "src" / package).exists() or (existing / package).exists()
            ):
                raise ValueError(f"Python package already exists in: {existing.name}")
    instructions = root / ".github" / "instructions" / f"{name}.instructions.md"
    if instructions.exists() or instructions.is_symlink():
        raise ValueError(f"Scoped instructions already exist: {instructions}")

    template_dir, files = TEMPLATES[kind]
    template = root / "templates" / template_dir
    if not template.is_dir():
        raise ValueError(f"Template not found: {template}")
    replacements = {
        "__PROJECT_NAME__": name,
        "__PACKAGE_NAME__": package,
        "__DISPLAY_NAME__": title,
        "__TODAY__": today or date.today().isoformat(),
    }

    planned: list[tuple[Path, str]] = []
    for filename in (*files, INSTRUCTIONS_TEMPLATE):
        source = template.joinpath(*filename.split("/"))
        if any(path.is_symlink() for path in (source, *source.parents) if path != root.parent):
            raise ValueError(f"Template must not contain symlinks: {source}")
        if not source.is_file():
            raise ValueError(f"Template file not found: {source}")
        relative = filename
        for token, value in replacements.items():
            relative = relative.replace(token, value)
        if TOKEN_PATTERN.search(relative):
            raise ValueError(f"Unresolved template token in path: {filename}")
        target = Path(relative)
        if target.is_absolute() or ".." in target.parts:
            raise ValueError(f"Invalid template destination: {relative}")
        planned.append((target, _render(source, replacements)))

    if not {Path(f) for f in REQUIRED[kind]}.issubset({path for path, _ in planned}):
        raise ValueError("Template is missing a required file.")
    if kind == "python" and Path("src") / package / "__init__.py" not in {p for p, _ in planned}:
        raise ValueError("Python template is missing its package marker.")
    project_meta = json.loads(dict(planned)[Path("project.json")])
    if project_meta.get("name") != name or project_meta.get("kind") != kind:
        raise ValueError("Template project.json name/kind do not match the request.")

    projects.mkdir(parents=True, exist_ok=True)
    destination.mkdir()
    created_instructions = False
    try:
        for relative, content in planned:
            if relative == Path(INSTRUCTIONS_TEMPLATE):
                instructions.parent.mkdir(parents=True, exist_ok=True)
                created_instructions = True
                instructions.write_text(content, encoding="utf-8")
                continue
            target = destination / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
    except OSError:
        shutil.rmtree(destination)
        if created_instructions and instructions.exists():
            instructions.unlink()
        raise
    return destination


NEXT_STEPS = {
    "python": "run `uv sync` in the project and commit uv.lock",
    "node": "run `npm install` in the project and commit package-lock.json",
    "reference": "add references and prompts",
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", help="Unique lowercase kebab-case project name")
    parser.add_argument("--kind", choices=sorted(TEMPLATES), default="python")
    parser.add_argument("--display-name", help="Human-readable project title")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    try:
        destination = create_project(root, args.name, args.display_name, args.kind)
    except (ValueError, OSError) as error:
        print(f"Unable to create project: {error}", file=sys.stderr)
        return 1
    print(f"Created {destination}")
    print(f"Created .github/instructions/{args.name}.instructions.md")
    print(f"Next: fill in README and project.json, {NEXT_STEPS[args.kind]},")
    print("replace the TODO line in the scoped instructions, and run")
    print("`python scripts/catalog.py`. No Git commands were run.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
