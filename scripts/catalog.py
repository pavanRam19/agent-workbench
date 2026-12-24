"""Validate projects/*/project.json and generate the README catalog and catalog.json.

Usage (from anywhere):
    python scripts/catalog.py           # rewrite README catalog section and catalog.json
    python scripts/catalog.py --check   # exit 1 if either is stale or metadata is invalid
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys


START = "<!-- catalog:start -->"
END = "<!-- catalog:end -->"
KINDS = {"python": "pyproject.toml", "node": "package.json", "reference": None}
STATUSES = {"experimental", "maintained", "archived"}
COMMAND_KEYS = {"setup", "lint", "typecheck", "test", "eval"}
REQUIRED = {"name", "kind", "summary", "status", "tags"}
OPTIONAL = {
    "title", "stack", "model_providers", "commands", "live_cost_notes", "docs", "last_reviewed",
}


class CatalogError(ValueError):
    pass


def _is_str_list(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) and v for v in value)


def _is_str_map(value: object) -> bool:
    return isinstance(value, dict) and all(
        isinstance(k, str) and isinstance(v, str) and v for k, v in value.items()
    )


def validate(project_dir: Path, meta: object) -> list[str]:
    where = f"{project_dir.name}/project.json"
    if not isinstance(meta, dict):
        return [f"{where}: must be a JSON object"]
    errors: list[str] = []
    missing = REQUIRED - meta.keys()
    unknown = meta.keys() - REQUIRED - OPTIONAL
    if missing:
        errors.append(f"{where}: missing {sorted(missing)}")
    if unknown:
        errors.append(f"{where}: unknown fields {sorted(unknown)}")
    if meta.get("name") != project_dir.name:
        errors.append(f"{where}: name must equal folder name {project_dir.name!r}")
    kind = meta.get("kind")
    if kind not in KINDS:
        errors.append(f"{where}: kind must be one of {sorted(KINDS)}")
    else:
        manifest = KINDS[kind]
        if manifest and not (project_dir / manifest).is_file():
            errors.append(f"{where}: kind {kind!r} requires {manifest}")
    for field in ("summary", "title", "stack", "live_cost_notes"):
        value = meta.get(field)
        if field in meta and (not isinstance(value, str) or not value.strip() or "\n" in value):
            errors.append(f"{where}: {field} must be a nonempty single-line string")
    if meta.get("status") not in STATUSES:
        errors.append(f"{where}: status must be one of {sorted(STATUSES)}")
    for field in ("tags", "model_providers"):
        if field in meta and not _is_str_list(meta[field]):
            errors.append(f"{where}: {field} must be a list of nonempty strings")
    commands = meta.get("commands", {})
    if not _is_str_map(commands):
        errors.append(f"{where}: commands must map names to nonempty strings")
    elif set(commands) - COMMAND_KEYS:
        errors.append(f"{where}: unknown commands {sorted(set(commands) - COMMAND_KEYS)}")
    docs = meta.get("docs", {})
    if not _is_str_map(docs):
        errors.append(f"{where}: docs must map names to relative paths")
    else:
        for label, rel in docs.items():
            target = (project_dir / rel).resolve()
            if not target.is_relative_to(project_dir.resolve()) or not target.exists():
                errors.append(f"{where}: docs.{label} path not found in project: {rel}")
    reviewed = meta.get("last_reviewed")
    if reviewed is not None and (
        not isinstance(reviewed, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", reviewed)
    ):
        errors.append(f"{where}: last_reviewed must be YYYY-MM-DD")
    return errors


def load_projects(root: Path) -> list[dict]:
    projects_dir = root / "projects"
    entries: list[dict] = []
    errors: list[str] = []
    if not projects_dir.is_dir():
        return entries
    for project_dir in sorted(projects_dir.iterdir(), key=lambda p: p.name):
        if project_dir.is_symlink():
            errors.append(f"{project_dir.name}: symlinked projects are not supported")
            continue
        if not project_dir.is_dir():
            continue
        meta_path = project_dir / "project.json"
        if not meta_path.is_file():
            errors.append(f"{project_dir.name}: missing project.json")
            continue
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            errors.append(f"{project_dir.name}/project.json: invalid JSON ({error})")
            continue
        problems = validate(project_dir, meta)
        if problems:
            errors.extend(problems)
        else:
            entries.append(meta)
    if errors:
        raise CatalogError("\n".join(errors))
    return entries


def _cell(text: str) -> str:
    return text.replace("|", "\\|")


def render_table(projects: list[dict]) -> str:
    lines = ["| Project | Kind | Summary | Stack | Status |", "| --- | --- | --- | --- | --- |"]
    for meta in projects:
        title = _cell(meta.get("title", meta["name"]))
        lines.append(
            f"| [{title}](projects/{meta['name']}/README.md) | {meta['kind']} "
            f"| {_cell(meta['summary'])} | {_cell(meta.get('stack', ''))} | {meta['status']} |"
        )
    if not projects:
        lines.append("| _No projects yet_ | | | | |")
    return "\n".join(lines)


def render_readme(readme: str, projects: list[dict]) -> str:
    if readme.count(START) != 1 or readme.count(END) != 1 or readme.index(START) > readme.index(END):
        raise CatalogError(f"README.md must contain one {START} ... {END} section")
    head, rest = readme.split(START, 1)
    _, tail = rest.split(END, 1)
    return f"{head}{START}\n{render_table(projects)}\n{END}{tail}"


def render_catalog(projects: list[dict]) -> str:
    keys = ("name", "title", "kind", "status", "summary", "stack", "tags", "commands")
    items = [
        {k: meta[k] for k in keys if k in meta} | {"path": f"projects/{meta['name']}"}
        for meta in projects
    ]
    return json.dumps({"projects": items}, indent=2, ensure_ascii=False) + "\n"


def build(root: Path) -> dict[Path, str]:
    projects = load_projects(root)
    readme = root / "README.md"
    return {
        readme: render_readme(readme.read_text(encoding="utf-8"), projects),
        root / "catalog.json": render_catalog(projects),
    }


def main(argv: list[str] | None = None, root: Path | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Fail if outputs are stale")
    args = parser.parse_args(argv)
    root = root or Path(__file__).resolve().parents[1]
    try:
        outputs = build(root)
    except CatalogError as error:
        print(f"Invalid project metadata:\n{error}", file=sys.stderr)
        return 1
    stale = [
        path.name
        for path, text in outputs.items()
        if not path.is_file() or path.read_text(encoding="utf-8") != text
    ]
    if args.check:
        if stale:
            print(f"Stale: {', '.join(stale)}. Run: python scripts/catalog.py", file=sys.stderr)
            return 1
        print("Catalog is up to date.")
        return 0
    for path, text in outputs.items():
        if path.name in stale:
            path.write_text(text, encoding="utf-8", newline="\n")
    print(f"Updated: {', '.join(stale)}" if stale else "Catalog is up to date.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
