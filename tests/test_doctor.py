"""make setup and make test-mac: what's missing says how to install it, and live checks say what broke."""

import io
import json
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import doctor  # noqa: E402
import notion_store  # noqa: E402


def done(stdout="", stderr="", code=0):
    return subprocess.CompletedProcess([], code, stdout, stderr)


class SetupTests(unittest.TestCase):
    def test_a_missing_tool_fails_with_the_line_that_installs_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = doctor.setup_checks(which=lambda name: None if name == "bun" else "/bin/" + name,
                                      version=(3, 12), root=Path(tmp), typst=lambda: False, token=False)
        by = {r["name"]: r for r in out}
        self.assertEqual((by["bun"]["status"], by["python"]["status"]), ("FAIL", "PASS"))
        self.assertIn("brew install oven-sh/bun/bun", by["bun"]["hint"])
        self.assertEqual(by["typst"]["status"], "WARN")
        self.assertEqual(by["pipeline_settings.json"]["status"], "FAIL")   # setup creates it
        self.assertEqual(by["persona.json"]["status"], "WARN")
        self.assertEqual(by["NOTION_TOKEN"]["status"], "WARN")

    def test_old_python_and_a_missing_claude(self):
        out = doctor.setup_checks(which=lambda name: None if name == "claude" else "/bin/x", version=(3, 9),
                                  root=ROOT, typst=lambda: True, token=True)
        by = {r["name"]: r for r in out}
        self.assertEqual(by["python"]["status"], "FAIL")
        self.assertEqual(by["claude"]["status"], "WARN")  # the Claude steps are optional

    def test_the_exit_code_follows_the_failures(self):
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(doctor.show([doctor.line("PASS", "a", "ok"), doctor.line("WARN", "b", "hm", "do x")]), 0)
            self.assertEqual(doctor.show([doctor.line("FAIL", "c", "broken", "fix it")]), 1)
        self.assertIn("-> fix it", out.getvalue())
        self.assertIn("1 failed: c", out.getvalue())


class MacTests(unittest.TestCase):
    def test_job_sources_pass_warn_or_fail_on_the_dry_run(self):
        ok = {"candidates": 12, "already_seen": 3, "source_errors": []}
        part = {"candidates": 4, "source_errors": [{"source": "himalayas-search", "error": "403"}]}
        none = {"candidates": 0, "source_errors": [{"source": "company-feeds", "error": "x"}]}
        for summary, status in ((ok, "PASS"), (part, "WARN"), (none, "FAIL")):
            with self.subTest(status=status):
                result = doctor.check_sources(run=lambda *a, s=summary, **k: done(json.dumps(s)))
                self.assertEqual(result["status"], status, result)
        broken = doctor.check_sources(run=lambda *a, **k: done("", "no settings at x; run init", 1))
        self.assertEqual(broken["status"], "FAIL")
        self.assertIn("no settings", broken["detail"])

    def test_claude_passes_only_on_its_answer_and_says_how_to_sign_in(self):
        self.assertEqual(doctor.check_claude(ask=lambda *a, **k: "Ready.", settings={})["status"], "PASS")
        self.assertEqual(doctor.check_claude(ask=lambda *a, **k: "hello", settings={})["status"], "FAIL")

        def not_signed_in(*a, **k):
            raise RuntimeError("Invalid API key · Please run /login")
        failed = doctor.check_claude(ask=not_signed_in, settings={})
        self.assertEqual(failed["status"], "FAIL")
        self.assertIn("sign in", failed["hint"])

    def test_the_claude_check_runs_as_the_reading_step(self):
        seen = {}

        def ask(prompt, settings, step):
            seen["step"] = step
            return "ready"
        doctor.check_claude(ask=ask, settings={})
        self.assertEqual(seen["step"], "reading")  # no tools, exactly as the pipeline reads postings

    def test_notion_without_a_token_is_skipped_and_without_a_database_says_setup(self):
        self.assertEqual(doctor.check_notion(token="", state={})["status"], "SKIP")
        self.assertIn("notion_store.py setup", doctor.check_notion(token="secret_x", state={})["hint"])
        calls = []
        ok = doctor.check_notion(api=lambda m, p: calls.append((m, p)) or {}, token="secret_x",
                                 state={"database_id": "abc"})
        self.assertEqual((ok["status"], calls), ("PASS", [("GET", "/databases/abc")]))

        def refused(method, path):
            raise notion_store.NotionError("Notion answered 404: not shared")
        self.assertEqual(doctor.check_notion(api=refused, token="secret_x", state={"database_id": "abc"})["status"],
                         "FAIL")

    def test_a_claude_cv_is_built_for_the_best_passing_lead(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "seen.json"
            state.write_text(json.dumps({"seen": {
                "a": {"key": "a", "company": "Low", "filter_verdict": "pass", "fit_score": 40},
                "b": {"key": "b", "company": "High", "filter_verdict": "pass", "fit_score": 90},
                "c": {"key": "c", "company": "Failed", "filter_verdict": "fail", "fit_score": 99}}}), encoding="utf-8")
            built = []

            def build(key, **kw):
                built.append(key)
                return {"pages": 1, "tailoring": {"rejected": 0}, "layout": {"ok": True}}
            with unittest.mock.patch.object(doctor, "_settings", return_value={}):
                result = doctor.check_claude_cv(build=build, state=state)
        self.assertEqual((result["status"], built), ("PASS", ["b"]))
        self.assertIn("High", result["detail"])


if __name__ == "__main__":
    unittest.main()
