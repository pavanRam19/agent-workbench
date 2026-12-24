"""agentStop hook: run fast offline checks for changed projects before an agent finishes.

Reads the hook event JSON on stdin. Prints {} to allow stopping, or
{"decision": "block", "reason": ...} with a bounded failure summary so the agent
takes another turn. After one forced continuation (stop_hook_active) it allows
stopping, to avoid long, costly loops; CI remains the gate.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
import json
from pathlib import Path
import shutil
import subprocess
import sys


TAIL_LINES = 30
TIMEOUT = 100
Runner = Callable[[list[str], Path], tuple[int, str]]


def run(command: list[str], cwd: Path) -> tuple[int, str]:
    executable = shutil.which(command[0])
    if executable is None:
        return -1, f"{command[0]} not found; skipped"
    try:
        result = subprocess.run(
            [executable, *command[1:]], cwd=cwd, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=TIMEOUT, check=False,
        )
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {TIMEOUT}s"
    return result.returncode, result.stdout + result.stderr


def changed_paths(root: Path) -> list[str]:
    result = subprocess.run(
        ["git", "status", "--porcelain", "-z", "--untracked-files=all"],
        cwd=root, capture_output=True, check=False,
    )
    if result.returncode != 0:
        return []
    entries = result.stdout.decode("utf-8", "replace").split("\0")
    paths, skip_next = [], False
    for entry in entries:
        if skip_next:
            skip_next = False
            continue
        if len(entry) < 4:
            continue
        status, path = entry[:2], entry[3:]
        paths.append(path)
        if "R" in status or "C" in status:
            skip_next = True
    return paths


def plan_checks(root: Path, paths: Iterable[str]) -> list[tuple[str, list[str], Path, set[int]]]:
    """Return (label, command, cwd, accepted exit codes) for the changed areas."""
    python = sys.executable or "python"
    checks: list[tuple[str, list[str], Path, set[int]]] = []
    projects: set[str] = set()
    repo_tooling = docs = False
    for path in paths:
        parts = Path(path).parts
        if len(parts) >= 3 and parts[0] == "projects":
            projects.add(parts[1])
        elif parts and parts[0] in {"scripts", "tests", "templates"}:
            repo_tooling = True
        elif path.endswith(".md") or path == "catalog.json":
            docs = True
    for name in sorted(projects):
        project = root / "projects" / name
        try:
            kind = json.loads((project / "project.json").read_text(encoding="utf-8"))["kind"]
        except (OSError, ValueError, KeyError):
            continue
        if kind == "python":
            for label, args in (
                ("ruff", ["ruff", "check", "."]),
                ("ruff format", ["ruff", "format", "--check", "."]),
                ("basedpyright", ["basedpyright"]),
            ):
                checks.append((f"{name}: {label}", ["uv", "run", *args], project, {0}))
            checks.append((f"{name}: pytest", ["uv", "run", "pytest", "-q", "--tb=short"],
                           project, {0, 5}))
        elif kind == "node" and (project / "node_modules").is_dir():
            checks.append((f"{name}: typecheck", ["npm", "run", "typecheck"], project, {0}))
            checks.append((f"{name}: test", ["npm", "test"], project, {0}))
        elif kind == "reference":
            docs = True
    if repo_tooling:
        checks.append(("repo: tooling tests",
                       [python, "-m", "unittest", "discover", "-s", "tests", "-q"], root, {0}))
    if repo_tooling or docs or projects:
        checks.append(("repo: catalog", [python, "scripts/catalog.py", "--check"], root, {0}))
        checks.append(("repo: links", [python, "scripts/check_links.py"], root, {0}))
    return checks


def evaluate(root: Path, event: dict, runner: Runner = run,
             paths: Iterable[str] | None = None) -> dict:
    if event.get("stop_hook_active") or event.get("stopHookActive"):
        return {}
    paths = changed_paths(root) if paths is None else list(paths)
    failures = []
    for label, command, cwd, accepted in plan_checks(root, paths):
        code, output = runner(command, cwd)
        if code == -1 or code in accepted:
            continue
        tail = "\n".join(output.strip().splitlines()[-TAIL_LINES:])
        failures.append(f"## {label} (exit {code})\n$ {' '.join(command)}\n{tail}")
    if not failures:
        return {}
    reason = (
        "Offline checks failed for changed files. Fix them from this output, rerun, "
        "and report the results:\n\n" + "\n\n".join(failures)
    )
    return {"decision": "block", "reason": reason}


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    try:
        event = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        event = {}
    print(json.dumps(evaluate(root, event if isinstance(event, dict) else {})))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
