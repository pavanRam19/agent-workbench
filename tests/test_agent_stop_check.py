import importlib.util
import json
from pathlib import Path
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("agent_stop_check", ROOT / "scripts" / "agent_stop_check.py")
assert SPEC is not None and SPEC.loader is not None
hook = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(hook)


class AgentStopHookTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for name, kind in (("py-app", "python"), ("notes", "reference"), ("web", "node")):
            project = self.root / "projects" / name
            project.mkdir(parents=True)
            (project / "project.json").write_text(json.dumps({"kind": kind}), encoding="utf-8")
        self.calls = []

    def runner(self, results=None):
        def fake(command, cwd):
            self.calls.append((command, cwd))
            return (results or {}).get(" ".join(command[2:4]), (0, "ok"))
        return fake

    def labels(self, paths):
        return [label for label, *_ in hook.plan_checks(self.root, paths)]

    def test_plans_checks_by_kind_and_area(self):
        labels = self.labels(["projects/py-app/src/x.py", "projects/web/src/a.ts", "projects/notes/a.md"])
        self.assertIn("py-app: pytest", labels)
        self.assertNotIn("web: test", labels)  # node_modules not installed
        self.assertIn("repo: links", labels)
        self.assertNotIn("repo: tooling tests", labels)
        self.assertIn("repo: tooling tests", self.labels(["scripts/catalog.py"]))
        self.assertEqual(self.labels([]), [])

    def test_allows_stop_when_checks_pass_or_no_tests_collected(self):
        runner = self.runner({"pytest -q": (5, "no tests ran")})
        self.assertEqual(hook.evaluate(self.root, {}, runner, ["projects/py-app/a.py"]), {})
        self.assertTrue(self.calls)

    def test_blocks_with_bounded_failure_summary(self):
        output = "\n".join(f"line {i}" for i in range(100))
        runner = self.runner({"basedpyright": (1, output)})
        result = hook.evaluate(self.root, {}, runner, ["projects/py-app/a.py"])
        self.assertEqual(result["decision"], "block")
        self.assertIn("py-app: basedpyright (exit 1)", result["reason"])
        self.assertIn("line 99", result["reason"])
        self.assertNotIn("line 50\n", result["reason"])

    def test_missing_tool_is_skipped_and_forced_continuation_allows_stop(self):
        runner = self.runner({"pytest -q": (-1, "uv not found; skipped")})
        self.assertEqual(hook.evaluate(self.root, {}, runner, ["projects/py-app/a.py"]), {})
        self.calls.clear()
        failing = self.runner({"basedpyright": (1, "error")})
        self.assertEqual(hook.evaluate(self.root, {"stop_hook_active": True}, failing,
                                       ["projects/py-app/a.py"]), {})
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
