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
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))

import dashboard  # noqa: E402
import fit_score  # noqa: E402
import notion_store  # noqa: E402
import rank_state  # noqa: E402


def lead(title, **over):
    base = {"title": title, "company": "Acme", "url": f"https://jobs.test/{title}", "status": "new",
            "first_seen": "2026-12-10", "fit": "high", "portal": "x",
            "filter_facts": {"workplace": "remote", "remote_scope": "worldwide", "pay": None}}
    base.update(over)
    return base


class Fixture(unittest.TestCase):
    """A repo with three leads, a tracker and drafts, and a local-source server on it."""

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


class DashboardCase(Fixture):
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
        self.assertIn("in_my_countries", state["filters"]["choices"]["region.mode"])

    def test_leads_carry_pay_in_the_filter_currency_for_sorting(self):
        (self.root / "job_filters.json").write_text(json.dumps({"pay": {"currency": "INR", "period": "month"}}),
                                                     encoding="utf-8")
        leads = {row["key"]: row for row in self.get_json("/api/state")["leads"]}
        mine = leads["a"]["pay_mine"]
        self.assertEqual((mine["currency"], mine["period"]), ("INR", "month"))
        self.assertEqual(mine["min"], round(2000 / 0.012))  # 2,000 USD a month at the default rate
        self.assertIsNone(leads["c"]["pay_mine"])  # no pay listed
        # A broken filters file costs the conversion, not the page.
        (self.root / "job_filters.json").write_text("{", encoding="utf-8")
        self.assertIsNone({r["key"]: r for r in self.get_json("/api/state")["leads"]}["a"]["pay_mine"])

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


class FakeStore:
    """Stands in for notion_store.NotionStore: no test talks to Notion."""

    def __init__(self, jobs=None, error=None):
        self.jobs, self.error, self.views, self.decisions = jobs or {}, error, 0, []

    def view(self):
        self.views += 1
        if self.error:
            raise notion_store.NotionError(self.error)
        return {k: dict(v) for k, v in self.jobs.items()}

    def set_decision(self, key, decision):
        if self.error:
            raise notion_store.NotionError(self.error)
        self.decisions.append((key, decision))
        return True


class NotionSourceTest(Fixture):
    def setUp(self):
        super().setUp()
        self.store = FakeStore({
            "a": {"title": "Alpha (edited in Notion)", "company": "Acme", "fit_score": 81, "fit_matched": ["python"],
                  "fit_missing": ["sql"], "user_decision": "shortlist", "salary": "INR 60,000 a month",
                  "page_url": "https://www.notion.so/abc"},
            "n": {"title": "Only in Notion", "company": "Northwind", "filter_verdict": "pass"},
        })
        self.server, self.token = dashboard.serve(self.root, 0, source="notion", make_store=lambda: self.store)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def test_leads_come_from_notion_joined_with_the_local_copy(self):
        state = self.get_json("/api/state")
        self.assertEqual(state["source"], {"kind": "notion"})
        leads = {row["key"]: row for row in state["leads"]}
        self.assertEqual(set(leads), {"a", "b", "c", "n"})
        a = leads["a"]
        self.assertEqual((a["title"], a["fit_score"], a["user_decision"]),
                         ("Alpha (edited in Notion)", 81, "shortlist"))
        self.assertEqual(a["pay"]["min"], 2000)  # the structured pay is only local
        self.assertEqual(a["notion_url"], "https://www.notion.so/abc")
        self.assertEqual(leads["n"]["company"], "Northwind")
        self.assertTrue(leads["n"]["only_in_notion"])
        self.assertNotIn("only_in_notion", leads["a"])
        self.assertNotIn("notion_url", leads["b"])

    def fresh(self):
        status, _, body, _ = self.request("GET", "/api/state?fresh=1", headers={"X-Dashboard-Token": self.token})
        self.assertEqual(status, 200, body)
        return json.loads(body)

    def test_notion_is_read_once_in_a_while_unless_the_page_asks_for_fresh(self):
        self.get_json("/api/state")
        self.get_json("/api/state")
        self.assertEqual(self.store.views, 1)
        self.get_json("/api/state?fresh=1")  # without the page's token: the cache
        self.assertEqual(self.store.views, 1)
        with mock.patch.object(dashboard, "NOTION_MIN_GAP", 0):
            self.fresh()
        self.assertEqual(self.store.views, 2)

    def test_even_fresh_reads_keep_a_gap_between_them(self):
        self.fresh()
        self.fresh()
        self.assertEqual(self.store.views, 1)

    def test_a_read_that_started_before_a_write_is_not_kept(self):
        ws = dashboard.Workspace(self.root, source="notion", make_store=lambda: self.store)
        original = self.store.view

        def view_then_write():
            jobs = original()
            ws._forget_notion()  # a decision lands while this read is under way
            return jobs

        self.store.view = view_then_write
        ws.notion_jobs()
        self.store.view = original
        ws.notion_jobs()
        self.assertEqual(self.store.views, 2)

    def test_when_notion_is_out_of_reach_the_local_copy_shows_and_says_why(self):
        self.store.error = "could not reach Notion (timed out)"
        state = self.fresh()
        self.assertIn("timed out", state["source"]["error"])
        self.assertEqual({row["key"] for row in state["leads"]}, {"a", "b", "c"})

    def test_a_decision_goes_to_the_local_copy_and_to_notion(self):
        status, _, body, _ = self.request("POST", "/api/leads/decision", {"key": "b", "decision": "skip"})
        self.assertEqual(status, 200, body)
        self.assertEqual(self.seen()["b"]["user_decision"], "skip")
        self.assertEqual(self.store.decisions, [("b", "skip")])
        self.assertNotIn("notion_error", json.loads(body))

    def test_a_decision_on_a_job_notion_has_no_row_for_yet_says_so(self):
        self.store.set_decision = lambda key, decision: False
        status, _, body, _ = self.request("POST", "/api/leads/decision", {"key": "c", "decision": "skip"})
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["notion_pending"])

    def test_the_server_reads_notion_with_one_short_try(self):
        with mock.patch.dict("os.environ", {"NOTION_TOKEN": "ntn_0123456789abcdefghij"}):
            store = dashboard.Workspace(self.root, source="notion")._notion_store()
        self.assertEqual((store.api._attempts, store.api._timeout), (1, dashboard.NOTION_TIMEOUT))

    def test_a_decision_notion_refuses_is_still_saved_here(self):
        self.store.error = "Notion answered 502: bad gateway"
        status, _, body, _ = self.request("POST", "/api/leads/decision", {"key": "b", "decision": "skip"})
        self.assertEqual(status, 200)
        self.assertIn("502", json.loads(body)["notion_error"])
        self.assertEqual(self.seen()["b"]["user_decision"], "skip")


class RunLockTest(Fixture):
    def test_writes_wait_for_a_pipeline_run_or_notion_sync(self):
        import pipeline
        with pipeline.RunLock(self.root / "job_scraper" / "pipeline.lock"):
            status, _, body, _ = self.request("POST", "/api/leads/decision", {"key": "a", "decision": "skip"})
            self.assertEqual(status, 409, body)
            self.assertIn("try again", json.loads(body)["error"])
            self.assertEqual(self.request("POST", "/api/filters", {"filters": {}})[0], 409)
        self.assertNotIn("user_decision", self.seen()["a"])
        self.assertEqual(self.request("POST", "/api/leads/decision", {"key": "a", "decision": "skip"})[0], 200)

    def test_the_local_source_never_touches_notion(self):
        ws = dashboard.Workspace(self.root, make_store=lambda: self.fail("asked for Notion"))
        self.assertEqual(ws.snapshot()["source"], {"kind": "local"})
        ws.set_decision("a", "shortlist")


class AddLeadTest(Fixture):
    def test_a_lead_found_by_hand_goes_through_the_filters_and_fit_score(self):
        (self.root / "fit_profile.json").write_text(json.dumps({"skills": [{"name": "Python", "level": "strong"}]}),
                                                    encoding="utf-8")
        lead = {"url": "https://x.com/founder/status/1", "title": "ML intern", "company": "Tiny AI",
                "location": "Remote", "salary": "", "description": "Remote ML internship, Python and SQL."}
        status, _, body, _ = self.request("POST", "/api/leads/add", {"lead": lead})
        self.assertEqual(status, 200, body)
        key = json.loads(body)["added"]
        entry = self.seen()[key]
        self.assertEqual((entry["portal"], entry["source"]), ("manual", "manual"))
        self.assertIn("filter_verdict", entry)
        self.assertEqual(entry["fit_matched"], ["python"])
        self.assertNotIn("description", entry)  # it fed the filters; the history keeps only what they found
        again = json.loads(self.request("POST", "/api/leads/add", {"lead": lead})[2])
        self.assertEqual((again["added"], again["reason"]), (None, "it's already in your leads"))

    def test_a_lead_needs_a_title_a_company_and_an_http_link(self):
        for lead in ({"url": "https://x.test/1"}, {"title": "Intern"}, {"title": "Intern", "url": "https://x.test/1"},
                     {"title": "Intern", "company": "A", "url": "javascript:alert(1)"},
                     {"title": "x" * 301, "company": "A", "url": "https://x.test/1"}):
            status, _, body, _ = self.request("POST", "/api/leads/add", {"lead": lead})
            self.assertEqual(status, 400, (lead, body))
        self.assertEqual(len(self.seen()), 3)


class SettingsTest(Fixture):
    """Every rule the search runs on can be changed from the page, and is checked before it is saved."""

    def read(self, name):
        return json.loads((self.root / name).read_text(encoding="utf-8"))

    def test_the_page_gets_every_settings_file_with_its_defaults(self):
        state = self.get_json("/api/state")
        self.assertFalse(state["pipeline"]["file_exists"])
        self.assertFalse(state["pipeline"]["config"]["portals"]["linkedin-search"]["enabled"])
        self.assertEqual(state["fit_profile"]["config"]["weights"]["required"], 2.0)
        self.assertEqual(state["fit_profile"]["choices"]["skills.level"], ["strong", "working", "learning"])
        self.assertEqual(state["watchlist"]["config"]["companies"], [])
        self.assertIn("lever", state["watchlist"]["choices"]["companies.ats"])

    def test_search_settings_save_only_what_differs_from_the_defaults(self):
        config = self.get_json("/api/state")["pipeline"]["config"]
        config["queries"] = ["machine learning intern"]
        config["portals"]["linkedin-search"]["enabled"] = True
        config["notion"]["enabled"] = True
        status, _, body, _ = self.request("POST", "/api/settings/pipeline", {"settings": config})
        self.assertEqual(status, 200, body)
        saved = self.read("pipeline_settings.json")
        self.assertEqual({k: v for k, v in saved.items() if k != "_comment"}, {
            "queries": ["machine learning intern"], "portals": {"linkedin-search": {"enabled": True}},
            "notion": {"enabled": True}})
        again = self.get_json("/api/state")["pipeline"]
        self.assertTrue(again["file_exists"])
        self.assertTrue(again["config"]["portals"]["linkedin-search"]["enabled"])
        self.assertEqual(again["config"]["portals"]["linkedin-search"]["searches"], [{"location": "Remote"}])

    def test_the_claude_command_changes_only_by_hand(self):
        (self.root / "pipeline_settings.json").write_text(json.dumps(
            {"reading": {"command": ["claude", "-p", "--model", "sonnet"]}}), encoding="utf-8")
        config = self.get_json("/api/state")["pipeline"]["config"]
        config["reading"]["command"] = ["claude", "-p", "--output-format", "json", "--verbose"]
        config["jobage_days"] = 7
        self.assertEqual(self.request("POST", "/api/settings/pipeline", {"settings": config})[0], 200)
        saved = self.read("pipeline_settings.json")
        self.assertEqual(saved["reading"]["command"], ["claude", "-p", "--model", "sonnet"])
        self.assertEqual(saved["jobage_days"], 7)
        # The search and ranking commands are kept from the file the same way.
        config = self.get_json("/api/state")["pipeline"]["config"]
        config["web_search"]["command"] = ["claude", "-p", "--verbose"]
        config["ranking"]["command"] = ["claude", "-p", "--verbose"]
        config["web_search"]["enabled"] = True
        self.assertEqual(self.request("POST", "/api/settings/pipeline", {"settings": config})[0], 200)
        saved = self.read("pipeline_settings.json")
        self.assertTrue(saved["web_search"]["enabled"])
        self.assertNotIn("command", saved["web_search"])
        self.assertNotIn("ranking", saved)

    def test_invalid_search_settings_are_refused_and_nothing_is_written(self):
        config = self.get_json("/api/state")["pipeline"]["config"]
        config["jobage_days"] = 400
        config["fit_bands"] = {"high": 30, "medium": 60}
        status, _, body, _ = self.request("POST", "/api/settings/pipeline", {"settings": config})
        self.assertEqual(status, 400)
        self.assertIn("jobage_days", json.loads(body)["error"])
        self.assertIn("fit_bands", json.loads(body)["error"])
        self.assertFalse((self.root / "pipeline_settings.json").exists())

    def test_an_unreadable_settings_file_is_never_saved_over(self):
        for name, path, body in (("pipeline", "/api/settings/pipeline", {"settings": {}}),
                                 ("fit_profile", "/api/settings/fit-profile", {"profile": {"skills": []}}),
                                 ("watchlist", "/api/settings/watchlist", {"companies": []}),
                                 ("filters", "/api/filters", {"filters": {}})):
            file = {"pipeline": "pipeline_settings.json", "fit_profile": "fit_profile.json",
                    "watchlist": "job_watchlist.json", "filters": "job_filters.json"}[name]
            (self.root / file).write_text("{nope", encoding="utf-8")
            view = self.get_json("/api/state")[name]
            self.assertTrue(view["broken"], name)
            status, _, reply, _ = self.request("POST", path, body)
            self.assertEqual(status, 400, name)
            self.assertIn("by hand", json.loads(reply)["error"])
            self.assertEqual((self.root / file).read_text(encoding="utf-8"), "{nope")

    def test_a_value_the_checks_refuse_still_shows_so_it_can_be_fixed(self):
        (self.root / "pipeline_settings.json").write_text(json.dumps(
            {"queries": ["ml intern"], "jobage_days": 120, "portals": {"linkedin-search": {"enabled": True}}}),
            encoding="utf-8")
        (self.root / "job_watchlist.json").write_text(json.dumps(
            {"companies": [{"name": "Acme", "ats": "workday", "slug": "acme"}]}), encoding="utf-8")
        (self.root / "fit_profile.json").write_text(json.dumps(
            {"skills": [{"name": "Python", "level": "expert"}]}), encoding="utf-8")
        state = self.get_json("/api/state")
        pipe = state["pipeline"]
        self.assertIn("jobage_days", pipe["error"])
        self.assertFalse(pipe["broken"])
        self.assertEqual((pipe["config"]["queries"], pipe["config"]["jobage_days"]), (["ml intern"], 120))
        self.assertTrue(pipe["config"]["portals"]["linkedin-search"]["enabled"])
        self.assertEqual(state["watchlist"]["config"]["companies"][0]["ats"], "workday")
        self.assertEqual(state["fit_profile"]["config"]["skills"][0]["level"], "expert")
        pipe["config"]["jobage_days"] = 30
        self.assertEqual(self.request("POST", "/api/settings/pipeline", {"settings": pipe["config"]})[0], 200)
        saved = self.read("pipeline_settings.json")
        self.assertEqual((saved["queries"], saved["jobage_days"]), (["ml intern"], 30))

    def test_a_request_of_the_wrong_shape_gets_a_clear_answer(self):
        status, _, body, _ = self.request("POST", "/api/settings/pipeline", {"settings": {"reading": "x"}})
        self.assertEqual(status, 400, body)
        self.assertIn("reading", json.loads(body)["error"])

    def test_skills_save_with_their_levels_and_stored_leads_are_scored_again(self):
        seen = self.seen()
        seen["a"]["fit_skills_found"] = ["python", "sql"]
        self.state.write_text(json.dumps({"seen": seen}), encoding="utf-8")
        profile = {"skills": [{"name": "Python", "level": "strong", "aliases": []},
                              {"name": "Kedro", "level": "working", "aliases": ["kedro pipelines"]}],
                   "weights": {**fit_score.DEFAULT_WEIGHTS, "required": 3.0}}
        status, _, body, _ = self.request("POST", "/api/settings/fit-profile", {"profile": profile})
        self.assertEqual(status, 200, body)
        saved = self.read("fit_profile.json")
        self.assertEqual(saved["skills"], [{"name": "Python", "level": "strong"},
                                           {"name": "Kedro", "level": "working", "aliases": ["kedro pipelines"]}])
        self.assertEqual(saved["weights"], {"required": 3.0})
        self.assertEqual(json.loads(body)["rescore"]["changed"], 1)
        self.assertEqual(self.seen()["a"]["fit_matched"], ["python"])
        view = self.get_json("/api/state")["fit_profile"]["config"]
        self.assertEqual(view["skills"][1]["aliases"], ["kedro pipelines"])

    def test_invalid_skills_are_refused(self):
        for profile in ({"skills": [{"name": "Python", "level": "expert"}]},
                        {"skills": [{"name": "Python"}, {"name": "python"}]},
                        {"skills": [], "weights": {"required": -1}}):
            self.assertEqual(self.request("POST", "/api/settings/fit-profile", {"profile": profile})[0], 400)
        self.assertFalse((self.root / "fit_profile.json").exists())

    def test_companies_save_after_checking_each_board(self):
        companies = [{"name": "Acme", "ats": "greenhouse", "slug": "acme", "region": "global"},
                     {"name": "Northwind", "ats": "lever", "slug": "northwind", "region": "eu"}]
        status, _, body, _ = self.request("POST", "/api/settings/watchlist", {"companies": companies})
        self.assertEqual(status, 200, body)
        self.assertEqual(self.read("job_watchlist.json")["companies"], [
            {"name": "Acme", "ats": "greenhouse", "slug": "acme"},
            {"name": "Northwind", "ats": "lever", "slug": "northwind", "region": "eu"}])
        moved = [{"name": "Northwind", "ats": "greenhouse", "slug": "northwind", "region": "eu"}]  # was Lever
        self.assertEqual(self.request("POST", "/api/settings/watchlist", {"companies": moved})[0], 200)
        self.assertEqual(self.read("job_watchlist.json")["companies"], [{"name": "Northwind", "ats": "greenhouse",
                                                                         "slug": "northwind"}])
        self.request("POST", "/api/settings/watchlist", {"companies": companies})
        bad = [{"name": "Acme", "ats": "workday", "slug": "acme"}]
        self.assertEqual(self.request("POST", "/api/settings/watchlist", {"companies": bad})[0], 400)
        self.assertEqual(len(self.read("job_watchlist.json")["companies"]), 2)


class InstallableAppTest(Fixture):
    def test_the_page_links_a_manifest_and_the_policy_allows_it_and_the_worker(self):
        _, _, body, res = self.request("GET", "/")
        self.assertIn(b'rel="manifest" href="/manifest.webmanifest"', body)
        csp = res.getheader("Content-Security-Policy")
        self.assertIn("manifest-src 'self'", csp)
        self.assertIn("worker-src 'self'", csp)
        status, ctype, manifest, _ = self.request("GET", "/manifest.webmanifest")
        self.assertEqual((status, ctype), (200, "application/manifest+json"))
        manifest = json.loads(manifest)
        self.assertEqual((manifest["start_url"], manifest["display"]), ("/", "standalone"))
        for icon in manifest["icons"]:
            status, ctype, data, _ = self.request("GET", icon["src"])
            self.assertEqual((status, ctype), (200, icon["type"]), icon["src"])
            if icon["type"] == "image/png":
                self.assertTrue(data.startswith(b"\x89PNG"))

    def test_the_page_fits_a_phone_screen_and_colours_its_bars_for_light_and_dark(self):
        _, _, body, _ = self.request("GET", "/")
        # viewport-fit=cover lets the bottom bar sit clear of the home indicator in an installed app.
        self.assertIn(b"viewport-fit=cover", body)
        self.assertIn(b'name="theme-color" content="#f6f6f7" media="(prefers-color-scheme: light)"', body)
        self.assertIn(b'name="theme-color" content="#08090a" media="(prefers-color-scheme: dark)"', body)
        manifest = json.loads(self.request("GET", "/manifest.webmanifest")[2])
        self.assertEqual((manifest["id"], manifest["scope"]), ("/", "/"))
        sizes = {icon["sizes"] for icon in manifest["icons"] if icon["type"] == "image/png"}
        self.assertTrue({"192x192", "512x512"} <= sizes)

    def test_every_file_the_page_needs_is_in_the_repository(self):
        import subprocess
        try:
            tracked = subprocess.run(["git", "ls-files", "tools/dashboard"], cwd=REPO, capture_output=True,
                                     text=True, check=True).stdout.split()
        except (OSError, subprocess.CalledProcessError):
            self.skipTest("not a git checkout")
        for name, _ in dashboard.STATIC_FILES.values():
            self.assertIn(f"tools/dashboard/{name}", tracked, f"{name} is not tracked; check .gitignore")

    def test_the_worker_stores_only_the_app_shell_and_is_versioned_by_its_files(self):
        status, ctype, body, _ = self.request("GET", "/sw.js")
        self.assertEqual(status, 200)
        self.assertIn("javascript", ctype)
        text = body.decode("utf-8")
        self.assertNotIn("__VERSION__", text)
        self.assertIn(f"shell-{dashboard._shell_version()}", text)
        shell = re.search(r"const SHELL = \[(.*?)\];", text, re.S).group(1)
        self.assertNotIn("/api", shell)
        self.assertNotIn("/files", shell)


class AllowedHostTest(Fixture):
    def setUp(self):
        super().setUp()
        self.server, self.token = dashboard.serve(self.root, 0, allowed_hosts=["Laptop.tail1234.ts.net."])
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def test_a_name_you_serve_over_https_is_answered_and_others_are_not(self):
        self.assertEqual(self.request("GET", "/api/state", host="laptop.tail1234.ts.net")[0], 200)
        self.assertEqual(self.request("GET", "/api/state", host="laptop.tail1234.ts.net:443")[0], 200)
        self.assertEqual(self.request("GET", "/api/state", host="evil.ts.net")[0], 403)
        body = {"key": "a", "decision": "skip"}
        status, _, _, _ = self.request("POST", "/api/leads/decision", body,
                                       {"Origin": "https://laptop.tail1234.ts.net"}, host="laptop.tail1234.ts.net")
        self.assertEqual(status, 200)
        self.assertEqual(self.request("POST", "/api/leads/decision", body, {"Origin": "http://laptop.tail1234.ts.net"},
                                      host="laptop.tail1234.ts.net")[0], 403)  # only over HTTPS

    def test_a_request_from_the_public_internet_through_tailscale_funnel_is_refused(self):
        status, _, _, _ = self.request("GET", "/api/state", headers={"Tailscale-Funnel-Request": "?1"},
                                       host="laptop.tail1234.ts.net")
        self.assertEqual(status, 403)

    def test_only_plain_host_names_are_taken(self):
        for bad in ("*.ts.net", "localhost", "10.0.0.5", "laptop", "a b.ts.net", "evil.com/x", ""):
            with self.assertRaises(ValueError, msg=bad):
                dashboard.allowed_host(bad)


PERSONA = {
    "name": "Asha Rao", "summary": "Developer who builds LLM tools in Python.",
    "contact": {"email": "asha@example.com"},
    "skills": [{"group": "AI", "items": ["Python", "LLM"]}],
    "projects": [{"name": "ragkit", "url": "https://github.com/asha/ragkit", "language": "Python",
                  "description": "Retrieval toolkit for LLM apps.",
                  "highlights": ["Built it in Python.", "Wrote its tests.", "Packaged it for PyPI."]}],
    "rules": {"github_user": "asha"},
}


class PhaseTwoTest(Fixture):
    """The CV, apply and outreach endpoints: each one a local file change, never a send."""

    def setUp(self):
        super().setUp()
        (self.root / "persona.json").write_text(json.dumps(PERSONA), encoding="utf-8")
        # No PDF in tests: a page from Typst would depend on what this machine has installed.
        patcher = mock.patch.object(dashboard.persona_cv, "_typst", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def post(self, path, body):
        status, _, raw, _ = self.request("POST", path, body)
        return status, json.loads(raw)

    def test_state_carries_the_persona_kpis_and_empty_outreach(self):
        state = self.get_json("/api/state")
        self.assertEqual(state["persona"]["projects"], 1)
        self.assertEqual(state["kpis"]["leads"], 3)
        self.assertEqual(state["kpis"]["applied"], 1)
        self.assertEqual(state["outreach"]["items"], [])
        self.assertIsNone(next(row for row in state["leads"] if row["key"] == "a")["cv"])
        self.assertEqual([(p["name"], p["tier"]) for p in state["projects"]["items"]], [("ragkit", None)])

    def test_a_project_tier_you_set_is_kept_in_the_memory(self):
        memory = {"version": 1, "projects": {"https://github.com/asha/ragkit": {
            "name": "ragkit", "url": "https://github.com/asha/ragkit", "review": {"tier": "P2", "why": "Small."},
            "facts": {"commits": 10, "my_commits": 9, "last_commit": "2026-12-01"}}}}
        (self.root / "project_memory.json").write_text(json.dumps(memory), encoding="utf-8")
        item = self.get_json("/api/state")["projects"]["items"][0]
        self.assertEqual((item["tier"], item["by"], item["mine"], item["why"]), ("P2", "claude", 90, "Small."))
        status, result = self.post("/api/projects/tier", {"name": "ragkit", "tier": "P0"})
        self.assertEqual((status, result["tier"]), (200, "P0"))
        self.assertEqual(self.get_json("/api/state")["projects"]["items"][0]["by"], "you")
        self.assertEqual(self.post("/api/projects/tier", {"name": "ragkit", "tier": "best"})[0], 400)
        self.assertEqual(self.post("/api/projects/tier", {"name": "nope", "tier": "P1"})[0], 400)

    def test_a_drafted_outreach_message_is_stored_checked_and_never_sent(self):
        self.assertEqual(self.post("/api/outreach/draft", {"key": "a", "kind": "cold"})[0], 400)  # search is off
        body = ("Hi Sam, I read on your site that the company builds tools for small teams. I'm a student who "
                "builds LLM tools in Python and would like to help as an intern. My ragkit project is a retrieval "
                "toolkit for LLM apps that I built in Python, wrote the tests for and packaged for PyPI, so other "
                "people can install it. Your role asks for Python work, which is what I do most days. Would you "
                "have a few minutes for a short call, or should I apply through the posting? My CV is attached, "
                "and thanks for reading it. Asha")
        answer = {"subject": "Could you refer me?", "body": body}
        with mock.patch.object(dashboard.outreach_draft.pipeline, "ask_claude", return_value=json.dumps(answer)), \
                mock.patch.object(dashboard.Workspace, "_settings",
                                  return_value={"tailoring": {"enabled": True}, "web_search": {"enabled": False},
                                                "outreach": {}}):
            # no name means Claude finds someone, which needs web search, and that's off here
            self.assertEqual(self.post("/api/outreach/draft", {"key": "a", "kind": "referral"})[0], 400)
            status, item = self.post("/api/outreach/draft", {"key": "a", "kind": "referral",
                                                             "contact": {"name": "Sam", "how": "college"}})
        self.assertEqual(status, 200, item)
        self.assertEqual((item["kind"], item["status"], item["contact"]["name"]), ("referral", "draft", "Sam"))
        self.assertEqual([i["id"] for i in self.get_json("/api/state")["outreach"]["items"]], [item["id"]])
        self.assertEqual(self.post("/api/outreach/draft", {"key": "a", "kind": "mail"})[0], 400)

    def test_build_cv_writes_the_files_and_the_lead_shows_them(self):
        status, result = self.post("/api/cv/build", {"key": "a"})
        self.assertEqual(status, 200, result)
        self.assertEqual(result["cv"]["projects"], ["ragkit"])
        self.assertEqual((result["cv"]["bullets"], result["cv"]["layout_ok"], result["cv"]["layout_problems"]),
                         (3, None, []))  # without Typst only the bullet counts are checked
        html = result["cv"]["files"]["html"]
        self.assertTrue(html.startswith("cv/persona/") and html.endswith("/cv.html"), html)
        alpha = next(row for row in self.get_json("/api/state")["leads"] if row["key"] == "a")
        self.assertEqual(alpha["cv"]["files"]["html"], html)
        self.assertIn(html, [d["path"] for d in self.get_json("/api/state")["drafts"]])

    def test_the_cv_page_is_served_sandboxed(self):
        html = self.post("/api/cv/build", {"key": "a"})[1]["cv"]["files"]["html"]
        status, ctype, body, res = self.request("GET", "/files/" + html)
        self.assertEqual(status, 200)
        self.assertIn("text/html", ctype)
        csp = res.getheader("Content-Security-Policy")
        self.assertIn("sandbox", csp)
        self.assertIn("default-src 'none'", csp)
        self.assertNotIn(b"<script", body)

    def test_build_with_claude_needs_tailoring_switched_on(self):
        with mock.patch.object(dashboard.pipeline, "ask_claude", side_effect=AssertionError("ran Claude")):
            status, result = self.post("/api/cv/build", {"key": "a", "claude": True})
        self.assertEqual(status, 400)
        self.assertIn("tailoring", result["error"])

    def test_an_unknown_lead_or_broken_persona_is_refused(self):
        self.assertEqual(self.post("/api/cv/build", {"key": "nope"})[0], 400)
        (self.root / "persona.json").write_text("{}", encoding="utf-8")
        self.assertEqual(self.post("/api/cv/build", {"key": "a"})[0], 400)
        self.assertIn("error", self.get_json("/api/state")["persona"])

    def test_apply_needs_the_cv_then_records_a_drafted_row(self):
        status, result = self.post("/api/apply", {"key": "a"})
        self.assertEqual(status, 400)
        self.assertIn("build the CV", result["error"])
        self.post("/api/cv/build", {"key": "a"})
        status, result = self.post("/api/apply", {"key": "a"})
        self.assertEqual(status, 200, result)
        self.assertEqual(result["apply_url"], "https://jobs.test/Alpha")
        tracker = (self.root / "job_search_tracker.csv").read_text(encoding="utf-8")
        self.assertIn(",Alpha,", tracker)
        self.assertIn(",drafted,", tracker)
        status, result = self.post("/api/apply/applied", {"key": "a"})
        self.assertEqual(status, 200, result)
        alpha = next(row for row in self.get_json("/api/state")["leads"] if row["key"] == "a")
        self.assertEqual(alpha["application"], "applied")

    def test_outreach_add_mark_and_bad_status(self):
        item = {"kind": "cold_email", "company": "Acme", "subject": "Hello", "body": "Hi Sam",
                "contact": {"name": "Sam", "email": "sam@acme.test", "source": "https://acme.test/team"}}
        status, added = self.post("/api/outreach/add", {"item": item})
        self.assertEqual(status, 200, added)
        self.assertEqual(added["status"], "draft")
        self.assertEqual(self.post("/api/outreach/add", {"item": item})[0], 400)  # no duplicate
        self.assertEqual(self.post("/api/outreach/mark", {"id": added["id"], "status": "deleted"})[0], 400)
        self.assertEqual(self.post("/api/outreach/mark", {"id": "nope", "status": "sent"})[0], 404)
        status, marked = self.post("/api/outreach/mark", {"id": added["id"], "status": "sent"})
        self.assertEqual(status, 200, marked)
        state = self.get_json("/api/state")
        self.assertEqual(state["outreach"]["items"][0]["status"], "sent")
        self.assertEqual(state["kpis"]["outreach_sent"], 1)
        self.assertEqual(self.post("/api/outreach/follow-ups", {})[1]["follow_ups"], [])  # not due yet

    def test_the_new_writes_need_the_token_too(self):
        for path in ("/api/cv/build", "/api/apply", "/api/apply/applied", "/api/outreach/add",
                     "/api/outreach/mark", "/api/outreach/follow-ups"):
            self.assertEqual(self.request("POST", path, {"key": "a"}, {"X-Dashboard-Token": "wrong"})[0], 403, path)
        self.assertFalse((self.root / "cv" / "persona").exists())


class DashboardSourceTest(unittest.TestCase):
    """The page never builds HTML from strings and never talks to anything but this server."""

    def test_script_uses_no_html_injection_or_outside_requests(self):
        source = (REPO / "tools" / "dashboard" / "app.js").read_text(encoding="utf-8")
        for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
            self.assertNotIn(banned, source, banned)
        self.assertNotIn("http://", source.replace('"http:"', ""))
        self.assertNotIn("mailto:", source)

    def test_server_reaches_out_only_through_the_notion_store(self):
        # With --source notion, tools/notion_store.py talks to api.notion.com; the server itself never does.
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
        from datetime import date
        with TemporaryDirectory() as tmp:
            state = Path(tmp) / "seen_jobs.json"
            state.write_text(json.dumps({"seen": {
                "top": lead("Top", fit="high"),
                "picked": lead("Picked", fit="low", filter_verdict="fail", user_decision="shortlist"),
                "gone": lead("Gone", fit="high", user_decision="skip"),
                "failed": lead("Failed", fit="high", filter_verdict="fail"),
            }}), encoding="utf-8")
            args = argparse.Namespace(state=state, tracker=Path(tmp) / "none.csv", all=False, focus=None,
                                      limit=10, include_filtered=False, today=date.today())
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
