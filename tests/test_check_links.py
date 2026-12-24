import importlib.util
from pathlib import Path
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("check_links", ROOT / "scripts" / "check_links.py")
assert SPEC is not None and SPEC.loader is not None
links = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(links)


class LinkCheckTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "docs").mkdir()
        (self.root / "docs" / "target.md").write_text(
            "# Title\n\n## Why it's `fast` — really\n\n```\n# not a heading\n```\n", encoding="utf-8"
        )

    def errors(self, text):
        source = self.root / "index.md"
        source.write_text(text, encoding="utf-8")
        return links.check_file(source)

    def test_valid_files_anchors_and_skipped_links(self):
        text = (
            "[a](docs/target.md) [b](docs/target.md#why-its-fast--really) [c](#local)\n"
            "[web](https://example.com/x) [tok](projects/__PROJECT_NAME__/README.md)\n"
            "`[code](missing.md)`\n```\n[fenced](missing.md)\n```\n# Local\n"
        )
        self.assertEqual(self.errors(text), [])

    def test_reports_missing_files_and_anchors(self):
        errors = self.errors("[x](docs/nope.md)\n[y](docs/target.md#not-a-heading)\n![i](img.png)\n")
        self.assertEqual(len(errors), 3)
        self.assertIn("missing target docs/nope.md", errors[0])
        self.assertIn("missing anchor #not-a-heading", errors[1])

    def test_skips_plan_and_dependency_folders(self):
        for folder in ("docs/plan/task", "node_modules/pkg"):
            path = self.root / folder / "bad.md"
            path.parent.mkdir(parents=True)
            path.write_text("[x](missing.md)", encoding="utf-8")
        self.assertEqual(links.main([str(self.root)]), 0)


if __name__ == "__main__":
    unittest.main()
