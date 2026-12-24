from contextlib import redirect_stderr
import importlib.util
from io import StringIO
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("new_project", ROOT / "scripts" / "new_project.py")
assert SPEC is not None and SPEC.loader is not None
scaffolder = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(scaffolder)


class ScaffoldTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "repo"
        for template in ("python-project", "node-project", "reference-project"):
            shutil.copytree(ROOT / "templates" / template, self.root / "templates" / template)

    def assert_no_tokens(self, *paths):
        for path in paths:
            files = [path] if path.is_file() else [f for f in path.rglob("*") if f.is_file()]
            for file in files:
                self.assertNotRegex(file.read_text(encoding="utf-8"), scaffolder.TOKEN_PATTERN)

    def test_each_kind_creates_project_metadata_and_scoped_instructions(self):
        markers = {"python": "pyproject.toml", "node": "package.json", "reference": "references"}
        for kind, marker in markers.items():
            with self.subTest(kind=kind):
                name = f"{kind}-demo"
                project = scaffolder.create_project(
                    self.root, name, 'Demo "Q"', kind=kind, today="2026-01-02"
                )
                meta = json.loads((project / "project.json").read_text(encoding="utf-8"))
                self.assertEqual((meta["name"], meta["kind"]), (name, kind))
                self.assertEqual(meta["last_reviewed"], "2026-01-02")
                self.assertIn('Demo "Q"', meta["summary"])
                self.assertTrue((project / marker).exists())
                instructions = self.root / ".github" / "instructions" / f"{name}.instructions.md"
                self.assertIn(f'applyTo: "projects/{name}/**"', instructions.read_text(encoding="utf-8"))
                self.assert_no_tokens(project, instructions)
        package = json.loads((self.root / "projects" / "node-demo" / "package.json").read_text(encoding="utf-8"))
        self.assertEqual(package["name"], "node-demo")

    def test_refuses_existing_scoped_instructions_without_writes(self):
        instructions = self.root / ".github" / "instructions" / "example.instructions.md"
        instructions.parent.mkdir(parents=True)
        instructions.write_text("keep", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "instructions already exist"):
            scaffolder.create_project(self.root, "example", kind="reference")
        self.assertEqual(instructions.read_text(encoding="utf-8"), "keep")
        self.assertFalse((self.root / "projects").exists())

    def test_rejects_unknown_kind(self):
        with self.assertRaisesRegex(ValueError, "Unknown project kind"):
            scaffolder.create_project(self.root, "example", kind="rust")

    def test_creates_unique_package_and_replaces_tokens(self):
        project = scaffolder.create_project(self.root, "document-tools", 'Document "Tools"')
        manifest = tomllib.loads((project / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(manifest["project"]["name"], "document-tools")
        self.assertEqual(manifest["project"]["description"], 'Document "Tools" project foundation')
        self.assertTrue((project / "src" / "document_tools" / "__init__.py").is_file())
        for file in project.rglob("*"):
            if file.is_file():
                self.assertNotRegex(file.read_text(encoding="utf-8"), scaffolder.TOKEN_PATTERN)
        second = scaffolder.create_project(self.root, "another-tool")
        self.assertTrue((second / "src" / "another_tool" / "__init__.py").is_file())

    def test_rejects_invalid_names_without_writes(self):
        for name in ("../escape", r"..\escape", "Upper", "bad_name", "1name", "class", "", "a--b"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                scaffolder.create_project(self.root, name)
        self.assertFalse((self.root / "projects").exists())

    def test_preserves_existing_destination(self):
        existing = self.root / "projects" / "existing"
        existing.mkdir(parents=True)
        marker = existing / "keep.txt"
        marker.write_text("unchanged", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "already exists"):
            scaffolder.create_project(self.root, "existing")
        self.assertEqual(marker.read_text(encoding="utf-8"), "unchanged")

    def test_rejects_normalized_and_actual_package_collisions(self):
        (self.root / "projects" / "document_tools").mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "collides"):
            scaffolder.create_project(self.root, "document-tools")
        (self.root / "projects" / "different" / "src" / "custom_package").mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "already exists in"):
            scaffolder.create_project(self.root, "custom-package")

    def test_invalid_template_fails_before_creation(self):
        manifest = self.root / "templates" / "python-project" / "pyproject.toml"
        manifest.write_text("__UNKNOWN_TOKEN__", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Unresolved"):
            scaffolder.create_project(self.root, "example")
        self.assertFalse((self.root / "projects").exists())

    def test_does_not_copy_local_template_artifacts(self):
        template = self.root / "templates" / "python-project"
        for relative in ((".env",), (".venv", "private.txt"), ("docs", "plan", "local.md")):
            file = template.joinpath(*relative)
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("local only", encoding="utf-8")
        project = scaffolder.create_project(self.root, "example", 'Title """ quoted')
        self.assertFalse((project / ".env").exists())
        self.assertFalse((project / ".venv").exists())
        self.assertFalse((project / "docs" / "plan").exists())
        compile((project / "src" / "example" / "__init__.py").read_text(), "__init__.py", "exec")

    def test_write_failure_cleans_only_new_project(self):
        existing = self.root / "projects" / "keep"
        existing.mkdir(parents=True)
        with patch.object(Path, "write_text", side_effect=PermissionError("write denied")):
            with self.assertRaises(PermissionError):
                scaffolder.create_project(self.root, "example")
        self.assertFalse((self.root / "projects" / "example").exists())
        self.assertFalse((self.root / ".github" / "instructions" / "example.instructions.md").exists())
        self.assertTrue(existing.is_dir())

    def test_cli_uses_script_root_from_another_directory(self):
        scripts = self.root / "scripts"
        scripts.mkdir()
        shutil.copy2(ROOT / "scripts" / "new_project.py", scripts / "new_project.py")
        result = subprocess.run(
            [sys.executable, str(scripts / "new_project.py"), "new-tool"],
            cwd=self.temp.name, capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.root / "projects" / "new-tool" / "pyproject.toml").is_file())

    def test_cli_reports_failure_with_nonzero_status(self):
        errors = StringIO()
        with patch.object(sys, "argv", ["new_project.py", "../escape"]), redirect_stderr(errors):
            self.assertEqual(scaffolder.main(), 1)
        self.assertIn("Unable to create project", errors.getvalue())


if __name__ == "__main__":
    unittest.main()
