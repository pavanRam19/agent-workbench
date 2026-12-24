import importlib.util
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("catalog", ROOT / "scripts" / "catalog.py")
assert SPEC is not None and SPEC.loader is not None
catalog = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(catalog)

README = "# Repo\n\n## Projects\n\n<!-- catalog:start -->\nold\n<!-- catalog:end -->\n\nKeep me.\n"


class CatalogTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "README.md").write_text(README, encoding="utf-8")

    def add(self, folder, manifest="pyproject.toml", **overrides):
        name = folder
        project = self.root / "projects" / folder
        project.mkdir(parents=True)
        (project / "README.md").write_text("x", encoding="utf-8")
        if manifest:
            (project / manifest).write_text("", encoding="utf-8")
        meta = {"name": name, "kind": "python", "summary": f"{name} | tool", "status": "experimental",
                "tags": ["t"], "docs": {"readme": "README.md"}} | overrides
        (project / "project.json").write_text(json.dumps(meta), encoding="utf-8")

    def run_main(self, *argv):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = catalog.main(list(argv), root=self.root)
        return code, out.getvalue() + err.getvalue()

    def test_generates_sorted_escaped_table_and_json_then_check_passes(self):
        self.add("zeta", title="Zeta Tool")
        self.add("alpha", manifest=None, kind="reference")
        self.assertEqual(self.run_main("--check")[0], 1)
        self.assertEqual(self.run_main()[0], 0)
        readme = (self.root / "README.md").read_text(encoding="utf-8")
        self.assertLess(readme.index("[alpha]"), readme.index("[Zeta Tool]"))
        self.assertIn("alpha \\| tool", readme)
        self.assertTrue(readme.endswith("Keep me.\n"))
        self.assertNotIn("old", readme)
        data = json.loads((self.root / "catalog.json").read_text(encoding="utf-8"))
        self.assertEqual([p["path"] for p in data["projects"]], ["projects/alpha", "projects/zeta"])
        self.assertEqual(self.run_main("--check"), (0, "Catalog is up to date.\n"))

    def test_invalid_metadata_reports_all_problems_without_writing(self):
        self.add("bad", name="other", kind="python", status="done", extra=1,
                 docs={"x": "../outside.md"}, last_reviewed="24-12-2026")
        (self.root / "projects" / "nometa").mkdir()
        code, output = self.run_main()
        self.assertEqual(code, 1)
        for expected in ("name must equal", "status must be", "unknown fields", "docs.x",
                         "last_reviewed", "nometa: missing project.json"):
            self.assertIn(expected, output)
        self.assertIn("old", (self.root / "README.md").read_text(encoding="utf-8"))

    def test_kind_requires_its_manifest(self):
        self.add("web", manifest=None, kind="node")
        code, output = self.run_main("--check")
        self.assertEqual(code, 1)
        self.assertIn("requires package.json", output)

    def test_missing_markers_is_an_error(self):
        (self.root / "README.md").write_text("# Repo\n", encoding="utf-8")
        self.assertEqual(self.run_main()[0], 1)


if __name__ == "__main__":
    unittest.main()
