"""Tests for tools/dashboard.py, the local job-search dashboard.

The dashboard writes three things and only three: a shortlist/skip mark on a
lead in seen_jobs.json, the user's job_filters.json (followed by a re-check of
stored leads), and approve/reject marks in review_marks.json. These pin that,
plus the guards that keep any other web page from driving it: it answers only
to a 127.0.0.1/localhost Host, a POST needs the page's token, a same-origin
Origin and JSON, and only allowlisted draft files can be read.
"""
import http.client
import json
import re
import sys
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))

import dashboard  # noqa: E402
import rank_state  # noqa: E402


def lead(title, **over):
    base = {"title": title, "company": "Acme", "url": f"https://jobs.test/{title}", "status": "new",
            "first_seen": "2026-12-10", "fit": "high", "portal": "x",
            "filter_facts": {"workplace": "remote", "remote_scope": "worldwide", "pay": None}}
    base.update(over)
    return base


class DashboardCase(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        (self.root / "job_scraper").mkdir()
        self.state = self.root / "job_scraper" / "seen_jobs.json"
        self.state.write_text(json.dumps({"seen": {
            "a": lead("Alpha", filter_facts={"workplace": "remote", "remote_scope": "worldwide",
                                             "pay": {"min": 2000, "max": None, "currency": "USD", "period": "month"}}),
            "b": lead("Beta", fit="low", filter_facts={"workplace": "remote", "remote_scope": "worldwide",
                                                       "pay": {"min": 200, "max": 300, "currency": "USD",
                                                               "period": "month"}}),
            "c": lead("Gamma", fit="low"),  # lists no pay
        }}), encoding="utf-8")
        (self.root / "job_search_tracker.csv").write_text(
            ",".join(dashboard.TRACKER_FIELDS) + "\n2026-12-01,Acme,AI,Intern,internship,email,applied,,4,,,,,\n",
            encoding="utf-8")
        for rel, body in (("cv/main_acme_intern.tex", "\\documentclass{article}"),
                          ("cv/main_example.tex", "template"),
                          ("cover_letters/cover_acme_intern.txt", "Dear team"),
                          ("drafts/emails/acme_founder.md", "Subject: hello"),
                          ("job_search_tracker.txt", "not a draft")):
            path = self.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body, encoding="utf-8")

        self.server, self.token = dashboard.serve(self.root, 0)
        self.port = self.server.server_address[1]
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, method, path, body=None, headers=None, host=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        self.addCleanup(conn.close)
        hdrs = {"Host": host or f"127.0.0.1:{self.port}"}
        payload = None
        if body is not None:
            payload = json.dumps(body).encode("utf-8")
            hdrs.update({"Content-Type": "application/json", "X-Dashboard-Token": self.token,
                         "Origin": f"http://127.0.0.1:{self.port}"})
        hdrs.update(headers or {})
        conn.request(method, path, body=payload, headers=hdrs)
        res = conn.getresponse()
        return res.status, res.getheader("Content-Type") or "", res.read(), res

    def get_json(self, path):
        status, _, body, _ = self.request("GET", path)
        self.assertEqual(status, 200, body)
        return json.loads(body)

    def seen(self):
        return json.loads(self.state.read_text(encoding="utf-8"))["seen"]

    # -- pages and guards
    def test_page_carries_token_and_strict_headers(self):
        status, ctype, body, res = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", ctype)
        self.assertIn(self.token.encode(), body)
        self.assertNotIn(b"__TOKEN__", body)
        self.assertIn("script-src 'self'", res.getheader("Content-Security-Policy"))
        self.assertEqual(res.getheader("X-Content-Type-Options"), "nosniff")

    def test_foreign_host_is_refused(self):
        status, _, _, _ = self.request("GET", "/api/state", host=f"evil.test:{self.port}")
        self.assertEqual(status, 403)

    def test_post_needs_token_origin_and_json(self):
        body = {"key": "a", "decision": "shortlist"}
        self.assertEqual(self.request("POST", "/api/leads/decision", body, {"X-Dashboard-Token": "wrong"})[0], 403)
        self.assertEqual(self.request("POST", "/api/leads/decision", body, {"Origin": "https://evil.test"})[0], 403)
        self.assertEqual(self.request("POST", "/api/leads/decision", body, {"Content-Type": "text/plain"})[0], 415)
        self.assertNotIn("user_decision", self.seen()["a"])

    # -- reading
    def test_state_lists_leads_applications_drafts_and_filters(self):
        state = self.get_json("/api/state")
        self.assertEqual({row["title"] for row in state["leads"]}, {"Alpha", "Beta", "Gamma"})
        alpha = next(row for row in state["leads"] if row["key"] == "a")
        self.assertEqual(alpha["pay"]["min"], 2000)
        self.assertEqual(state["applications"][0]["company"], "Acme")
        self.assertEqual(sorted(d["path"] for d in state["drafts"]),
                         ["cover_letters/cover_acme_intern.txt", "cv/main_acme_intern.tex",
                          "drafts/emails/acme_founder.md"])
        self.assertFalse(state["filters"]["file_exists"])
        self.assertIn("internship", state["filters"]["choices"]["role.types"])

    def test_missing_scraper_state_is_an_empty_list_not_an_error(self):
        self.state.unlink()
        self.assertEqual(self.get_json("/api/state")["leads"], [])

    def test_only_allowlisted_draft_files_are_served(self):
        status, ctype, body, res = self.request("GET", "/files/cv/main_acme_intern.tex")
        self.assertEqual(status, 200)
        self.assertTrue(ctype.startswith("text/plain"))
        self.assertIn("sandbox", res.getheader("Content-Security-Policy"))
        for path in ("/files/job_search_tracker.txt", "/files/cv/main_example.tex", "/files/../etc/passwd",
                     "/files/cv/..%2F..%2Fjob_search_tracker.csv", "/files/job_scraper/seen_jobs.json"):
            self.assertEqual(self.request("GET", path)[0], 404, path)

    def test_symlinked_draft_is_not_served(self):
        target = self.root / "secret.txt"
        target.write_text("secret", encoding="utf-8")
        link = self.root / "cv" / "main_link.txt"
        try:
            link.symlink_to(target)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks not available")
        self.assertEqual(self.request("GET", "/files/cv/main_link.txt")[0], 404)

    # -- writing
    def test_shortlist_skip_and_undo_write_user_decision(self):
        status, _, _, _ = self.request("POST", "/api/leads/decision", {"key": "a", "decision": "shortlist"})
        self.assertEqual(status, 200)
        self.assertEqual(self.seen()["a"]["user_decision"], "shortlist")
        self.assertIn("user_decision_date", self.seen()["a"])
        self.request("POST", "/api/leads/decision", {"key": "a", "decision": None})
        self.assertNotIn("user_decision", self.seen()["a"])
        self.assertEqual(self.request("POST", "/api/leads/decision", {"key": "a", "decision": "apply"})[0], 400)
        self.assertEqual(self.request("POST", "/api/leads/decision", {"key": "zzz", "decision": "skip"})[0], 404)
        self.assertEqual(self.seen()["b"]["title"], "Beta")  # other entries untouched

    def test_saving_filters_writes_the_file_and_rechecks_leads(self):
        status, _, body, _ = self.request("POST", "/api/filters", {"filters": {"pay": {"min_amount": 1000,
                                                                                       "keep_unlisted": False}}})
        self.assertEqual(status, 200, body)
        saved = json.loads((self.root / "job_filters.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["pay"]["min_amount"], 1000)
        seen = self.seen()
        self.assertEqual(seen["a"]["filter_verdict"], "pass")
        self.assertEqual(seen["b"]["filter_verdict"], "fail")   # pays too little
        self.assertEqual(seen["c"]["filter_verdict"], "fail")   # lists no pay, and keep_unlisted is off
        self.assertEqual(json.loads(body)["rescreen"]["fail"], 2)

    def test_invalid_filters_are_refused_and_nothing_is_written(self):
        status, _, _, _ = self.request("POST", "/api/filters", {"filters": {"role": {"types": ["astronaut"]}}})
        self.assertEqual(status, 400)
        self.assertFalse((self.root / "job_filters.json").exists())

    def test_draft_marks_are_local_and_reversible(self):
        status, _, _, _ = self.request("POST", "/api/drafts/mark", {"path": "drafts/emails/acme_founder.md",
                                                                   "mark": "approved"})
        self.assertEqual(status, 200)
        marks = json.loads((self.root / "job_scraper" / "review_marks.json").read_text(encoding="utf-8"))
        self.assertEqual(marks["drafts/emails/acme_founder.md"]["mark"], "approved")
        mark = next(d for d in self.get_json("/api/state")["drafts"] if d["kind"] == "email")["mark"]
        self.assertEqual(mark, "approved")
        self.request("POST", "/api/drafts/mark", {"path": "drafts/emails/acme_founder.md", "mark": None})
        marks = json.loads((self.root / "job_scraper" / "review_marks.json").read_text(encoding="utf-8"))
        self.assertEqual(marks, {})
        self.assertEqual(self.request("POST", "/api/drafts/mark", {"path": "job_search_tracker.csv",
                                                                   "mark": "approved"})[0], 404)
        self.assertEqual(self.request("POST", "/api/drafts/mark", {"path": "drafts/emails/acme_founder.md",
                                                                   "mark": "sent"})[0], 400)


class DashboardSourceTest(unittest.TestCase):
    """The page never builds HTML from strings and never talks to anything but this server."""

    def test_script_uses_no_html_injection_or_outside_requests(self):
        source = (REPO / "tools" / "dashboard" / "app.js").read_text(encoding="utf-8")
        for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
            self.assertNotIn(banned, source, banned)
        self.assertNotIn("http://", source.replace('"http:"', ""))
        self.assertNotIn("mailto:", source)

    def test_server_makes_no_outbound_calls(self):
        source = (REPO / "tools" / "dashboard.py").read_text(encoding="utf-8")
        imports = re.findall(r"^\s*(?:import|from)\s+([\w.]+)", source, re.M)
        for banned in ("urllib.request", "smtplib", "http.client", "requests", "subprocess", "socket", "ftplib"):
            self.assertNotIn(banned, imports, banned)
        self.assertNotIn("urlopen", source)


class RankHonoursDashboardDecisions(unittest.TestCase):
    def test_skipped_left_out_and_shortlisted_first_even_if_filtered(self):
        import argparse
        import contextlib
        import io
        with TemporaryDirectory() as tmp:
            state = Path(tmp) / "seen_jobs.json"
            state.write_text(json.dumps({"seen": {
                "top": lead("Top", fit="high"),
                "picked": lead("Picked", fit="low", filter_verdict="fail", user_decision="shortlist"),
                "gone": lead("Gone", fit="high", user_decision="skip"),
                "failed": lead("Failed", fit="high", filter_verdict="fail"),
            }}), encoding="utf-8")
            args = argparse.Namespace(state=state, tracker=Path(tmp) / "none.csv", all=False, focus=None,
                                      limit=10, include_filtered=False)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rank_state.cmd_candidates(args)
            out = json.loads(buf.getvalue())
        self.assertEqual([row["title"] for row in out["selected"]], ["Picked", "Top"])
        self.assertEqual(out["selected"][0]["user_decision"], "shortlist")
        self.assertEqual(out["excluded_by_user"], 1)
        self.assertEqual(out["excluded_by_filters"], 1)


if __name__ == "__main__":
    unittest.main()
