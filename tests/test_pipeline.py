"""The scheduled pipeline: sources -> dedupe, filters, fit score -> optional model reading.

Every source and the model are fakes here: no test starts bun, claude or a
network request.
"""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import pipeline as pl  # noqa: E402
from tests._state_repo import make_state_repo  # noqa: E402

TODAY = date(2026, 12, 22)

FEED_RESULT = {
    "id": "lever:globex:a1", "title": "Data Engineering Intern", "company": "Globex",
    "location": "Bengaluru, India", "date": "2026-12-21", "url": "https://jobs.lever.co/globex/a1",
    "workplace_type": "remote", "employment_type": "internship", "salary": "INR 50,000 per month",
    "description": "Remote, open to candidates in India. Python, SQL and Airflow.", "ats": "lever",
}
HIMALAYAS_HIT = {"id": "acme/ml-intern", "title": "ML Intern", "company": "Acme", "location": "India",
                 "date": "2026-12-20", "url": "https://himalayas.app/companies/acme/jobs/ml-intern",
                 "employmentType": "Intern", "salary": "800-1200 USD monthly", "seniority": "Entry-level"}
HIMALAYAS_DETAIL = dict(HIMALAYAS_HIT, description="Remote worldwide. PyTorch and Python.")
SEARCH_RESULT = {"title": "Security Intern", "company": "Initech", "url": "https://initech.example/careers/sec-intern",
                 "location": "Remote, India", "salary": "INR 70,000 per month", "workplace_type": "remote",
                 "employment_type": "internship", "date": "2026-12-21",
                 "description": "Remote within India. Python, Linux and web penetration testing."}
RANK_ANSWER = {"scores": {"technical": 80, "experience": 60, "behavioral": 70, "career": 90},
               "location_verdict": "PASS", "language_gate": "PASS", "strengths": ["Python work"], "gaps": []}


def fake_search(prompts, results=None):
    def search(prompt, settings):
        prompts.append(prompt)
        return json.dumps({"results": [SEARCH_RESULT] if results is None else results})
    return search


class Workspace:
    """A throwaway repo layout with the user's files where the pipeline looks for them."""

    def __init__(self, settings=None, filters=None, profile=None, watchlist=None):
        self.tmp = tempfile.TemporaryDirectory()
        # rank_state.py writes only inside the job_scraper/ of its own repo, so the
        # ranking step runs a copy of it that lives in this workspace.
        self.root = make_state_repo(self.tmp.name)
        self._rank_state = mock.patch.object(pl, "RANK_STATE", self.root / "tools" / "rank_state.py")
        self._rank_state.start()
        self.paths = pl.Paths(
            settings=self.root / "pipeline_settings.json", filters=self.root / "job_filters.json",
            fit_profile=self.root / "fit_profile.json", watchlist=self.root / "job_watchlist.json",
            state=self.root / "job_scraper" / "seen_jobs.json", tracker=self.root / "job_search_tracker.csv",
            last_run=self.root / "job_scraper" / "last_run.json", lock=self.root / "job_scraper" / "pipeline.lock",
            portals=self.root / ".agents" / "skills")
        self.paths.settings.write_text(json.dumps(settings or {}), encoding="utf-8")
        if filters is not None:
            self.paths.filters.write_text(json.dumps(filters), encoding="utf-8")
        if profile is not None:
            self.paths.fit_profile.write_text(json.dumps(profile), encoding="utf-8")
        if watchlist is not None:
            self.paths.watchlist.write_text(json.dumps({"companies": watchlist}), encoding="utf-8")
        for name in ("himalayas-search", "linkedin-search"):
            cli = self.paths.portals / name / "cli" / "src"
            cli.mkdir(parents=True)
            (cli / "cli.ts").write_text("// stub", encoding="utf-8")

    def state(self):
        return json.loads(self.paths.state.read_text(encoding="utf-8"))["seen"]

    def close(self):
        self._rank_state.stop()
        self.tmp.cleanup()


def fake_portal(calls, search=None, detail=None, fail=None):
    def run(argv, timeout):
        calls.append(argv)
        portal = Path(argv[2]).parts[-4]
        if fail and portal == fail:
            return 1, "", '{"error": "boom", "code": "NETWORK"}'
        if argv[3] == "search":
            return 0, json.dumps({"meta": {"count": 1, "page": 1}, "results": search or [HIMALAYAS_HIT]}), ""
        return 0, json.dumps(detail or HIMALAYAS_DETAIL), ""
    return run


def fake_feeds(results=None):
    calls = []

    def search(entries, fetch, query=None, jobage=None, today=None):
        calls.append({"query": query, "jobage": jobage})
        return list(results if results is not None else [FEED_RESULT]), []
    search.calls = calls
    return search


class SettingsTests(unittest.TestCase):
    def test_example_file_matches_the_defaults(self):
        example = json.loads((ROOT / "pipeline_settings.example.json").read_text(encoding="utf-8"))
        example.pop("_comment")
        self.assertEqual(example, pl.DEFAULT_SETTINGS)

    def test_a_partial_file_keeps_the_defaults_it_leaves_out(self):
        ws = Workspace()
        self.addCleanup(ws.close)
        ws.paths.settings.write_text('{"queries": ["intern"], "reading": {"enabled": true}}', encoding="utf-8")
        settings = pl.load_settings(ws.paths.settings)
        self.assertTrue(settings["reading"]["enabled"])
        self.assertEqual(settings["reading"]["max_per_run"], 15)
        self.assertFalse(settings["portals"]["linkedin-search"]["enabled"])

    def test_switching_a_portal_off_needs_only_enabled(self):
        ws = Workspace(settings={"portals": {"himalayas-search": {"enabled": False}}})
        self.addCleanup(ws.close)
        settings = pl.load_settings(ws.paths.settings)
        self.assertFalse(settings["portals"]["himalayas-search"]["enabled"])
        self.assertEqual(settings["portals"]["himalayas-search"]["searches"], [{"type": "Intern"}])

    def test_example_settings_are_valid_with_linkedin_off(self):
        settings = pl.load_settings(ROOT / "pipeline_settings.example.json")
        self.assertFalse(settings["portals"]["linkedin-search"]["enabled"])
        self.assertFalse(settings["reading"]["enabled"])

    def test_bad_settings_are_refused_with_the_setting_named(self):
        cases = [
            ({"queries": "intern"}, "queries"),
            ({"jobage_days": -1}, "jobage_days"),
            ({"tailoring": {"enabled": "yes"}}, "tailoring.enabled"),
            ({"tailoring": {"command": ["claude", "--dangerously-skip-permissions"]}}, "tailoring.command"),
            ({"portals": {"../evil": {"enabled": True, "searches": []}}}, "portal name"),
            ({"portals": {"himalayas-search": {"enabled": True, "searches": [{"cookie": "x"}]}}}, "cookie"),
            ({"portals": {"himalayas-search": {"enabled": True, "searches": [{"location": "--help"}]}}}, "location"),
            ({"reading": {"enabled": True, "command": ["bash", "-c", "rm -rf ~"]}}, "reading.command"),
            ({"reading": {"command": ["claude", "-p", "--dangerously-skip-permissions"]}}, "permissions"),
            ({"reading": {"command": ["claude", "-p", "--allowedTools", "Bash"]}}, "permissions"),
            ({"portals": {"himalayas-search": {"enabled": True, "searches": [{"remote": "remote"}]}}}, "remote"),
            ({"portals": {"linkedin-search": {"enabled": True, "searches": [{"remote": "remote"}]}}}, "location"),
            ({"fit_bands": {"high": 30, "medium": 60}}, "fit_bands"),
            ({"web_search": {"enabled": True, "command": ["bash", "-c", "curl evil"]}}, "web_search.command"),
            ({"web_search": {"command": ["claude", "-p", "--allowedTools", "Bash"]}}, "permissions"),
            ({"web_search": {"max_results": 500}}, "web_search.max_results"),
            ({"ranking": {"command": ["claude", "-p", "--permission-mode", "bypassPermissions"]}}, "permissions"),
            ({"ranking": {"max_per_run": -1}}, "ranking.max_per_run"),
            ({"surprise": 1}, "unknown"),
        ]
        for change, needle in cases:
            with self.subTest(change=change):
                ws = Workspace(settings=change)
                self.addCleanup(ws.close)
                with self.assertRaisesRegex(ValueError, needle):
                    pl.load_settings(ws.paths.settings)

    def test_missing_settings_point_at_init(self):
        with self.assertRaisesRegex(ValueError, "init"):
            pl.load_settings(Path(tempfile.gettempdir()) / "no-pipeline-settings.json")


class PortalArgsTests(unittest.TestCase):
    def test_flags_are_built_from_the_allowed_keys_only(self):
        argv = pl.portal_argv(Path("/r/.agents/skills"), "himalayas-search", "search",
                              {"location": "IN", "type": "Intern", "worldwide": True}, query="ml", jobage=14, limit=20)
        cli = str(Path("/r/.agents/skills") / "himalayas-search" / "cli" / "src" / "cli.ts")  # backslashes on Windows
        self.assertEqual(argv[:4], ["bun", "run", cli, "search"])
        self.assertIn("--worldwide", argv)
        self.assertEqual(argv[argv.index("--location") + 1], "IN")
        self.assertEqual(argv[argv.index("--query") + 1], "ml")


class RunTests(unittest.TestCase):
    def run_pipeline(self, ws, portal=None, feeds=None, model=None, **kwargs):
        calls = []
        out = io.StringIO()
        with contextlib.redirect_stderr(io.StringIO()):
            summary = pl.run(ws.paths, today=TODAY, run_portal=portal or fake_portal(calls),
                             feeds_search=feeds or fake_feeds(), ask_model=model, which=lambda name: "/usr/bin/" + name,
                             **kwargs)
        out.write(json.dumps(summary))
        return summary, calls

    def test_a_run_stores_every_source_with_filters_and_fit(self):
        ws = Workspace(settings={"queries": ["intern"]}, filters={"region": {"countries": ["India"]}},
                       profile={"skills": [{"name": "Python", "level": "strong"}]},
                       watchlist=[{"name": "Globex", "ats": "lever", "slug": "globex"}])
        self.addCleanup(ws.close)
        summary, calls = self.run_pipeline(ws)
        seen = ws.state()
        self.assertEqual(summary["added"], 2)
        titles = {e["title"]: e for e in seen.values()}
        feed, hima = titles["Data Engineering Intern"], titles["ML Intern"]
        self.assertEqual((feed["portal"], feed["source"]), ("company-feeds", "cli"))
        self.assertEqual(hima["portal"], "himalayas-search")
        self.assertEqual(hima["employment_type"], "internship")
        self.assertIn("filter_verdict", feed)
        self.assertEqual(feed["fit_basis"], "keywords")
        self.assertNotIn("description", hima)
        self.assertTrue(any(c[3] == "detail" for c in calls))  # the description came from the portal's detail
        self.assertFalse(any("linkedin-search" in c[2] for c in calls))  # off by default
        self.assertTrue(json.loads(ws.paths.last_run.read_text(encoding="utf-8"))["ok"])

    def test_a_second_run_adds_nothing_new(self):
        ws = Workspace(settings={"queries": ["intern"]})
        self.addCleanup(ws.close)
        self.run_pipeline(ws)
        summary, _ = self.run_pipeline(ws)
        self.assertEqual(summary["added"], 0)

    def test_one_failing_source_is_reported_and_the_rest_are_stored(self):
        ws = Workspace(settings={"queries": ["intern"]},
                       watchlist=[{"name": "Globex", "ats": "lever", "slug": "globex"}])
        self.addCleanup(ws.close)
        calls = []
        summary, _ = self.run_pipeline(ws, portal=fake_portal(calls, fail="himalayas-search"))
        self.assertEqual(summary["added"], 1)
        self.assertEqual(summary["source_errors"][0]["source"], "himalayas-search")

    def test_without_bun_the_portals_are_skipped_not_fatal(self):
        ws = Workspace(settings={"queries": ["intern"]},
                       watchlist=[{"name": "Globex", "ats": "lever", "slug": "globex"}])
        self.addCleanup(ws.close)
        with contextlib.redirect_stderr(io.StringIO()):
            summary = pl.run(ws.paths, today=TODAY, run_portal=fake_portal([]), feeds_search=fake_feeds(),
                             which=lambda name: None)
        self.assertEqual(summary["added"], 1)
        self.assertIn("bun", summary["source_errors"][0]["error"])

    def test_details_are_capped_per_run(self):
        hits = [dict(HIMALAYAS_HIT, id=f"acme/job-{i}", title=f"ML Intern {i}",
                     url=f"https://himalayas.app/companies/acme/jobs/job-{i}") for i in range(5)]
        ws = Workspace(settings={"queries": ["intern"], "max_details_per_run": 2, "company_feeds": {"enabled": False}})
        self.addCleanup(ws.close)
        calls = []
        summary, _ = self.run_pipeline(ws, portal=fake_portal(calls, search=hits))
        self.assertEqual(sum(1 for c in calls if c[3] == "detail"), 2)
        self.assertEqual((summary["added"], summary["waiting_for_detail"]), (2, 3))
        summary, _ = self.run_pipeline(ws, portal=fake_portal(calls, search=hits))
        self.assertEqual(summary["added"], 2)  # the next run fetches the next ones

    def test_a_failed_detail_is_reported_and_left_for_the_next_run(self):
        ws = Workspace(settings={"queries": ["intern"], "company_feeds": {"enabled": False}})
        self.addCleanup(ws.close)

        def portal(argv, timeout):
            if argv[3] == "search":
                return 0, json.dumps({"results": [HIMALAYAS_HIT]}), ""
            return 1, "", '{"error": "consent wall", "code": "DETAIL_FAILED"}'

        summary, _ = self.run_pipeline(ws, portal=portal)
        self.assertEqual(summary["added"], 0)
        self.assertIn("consent wall", summary["source_errors"][0]["error"])

    def test_a_closed_posting_is_stored_as_expired(self):
        ws = Workspace(settings={"queries": ["intern"], "company_feeds": {"enabled": False}})
        self.addCleanup(ws.close)

        def portal(argv, timeout):
            if argv[3] == "search":
                return 0, json.dumps({"results": [HIMALAYAS_HIT]}), ""
            return 1, "", '{"error": "closed", "code": "JOB_CLOSED"}'

        self.run_pipeline(ws, portal=portal)
        self.assertEqual([e["status"] for e in ws.state().values()], ["expired"])

    def test_an_id_that_looks_like_a_flag_is_never_passed_to_the_portal(self):
        ws = Workspace(settings={"queries": ["intern"], "company_feeds": {"enabled": False}})
        self.addCleanup(ws.close)
        calls = []
        hit = dict(HIMALAYAS_HIT, id="--format=table")
        self.run_pipeline(ws, portal=fake_portal(calls, search=[hit]))
        self.assertFalse(any(c[3] == "detail" for c in calls))

    def test_a_broken_fit_profile_is_reported_and_the_run_goes_on(self):
        ws = Workspace(settings={"queries": ["intern"]}, profile={"skills": [{"name": "Go", "level": "guru"}]})
        self.addCleanup(ws.close)
        summary, _ = self.run_pipeline(ws)
        self.assertEqual(summary["added"], 1)
        self.assertIn("fit_profile.json", [e["source"] for e in summary["source_errors"]])

    def test_the_model_reading_runs_only_when_switched_on_and_only_on_jobs_that_passed(self):
        ws = Workspace(settings={"queries": ["intern"], "reading": {"enabled": True, "max_per_run": 5}},
                       filters={"region": {"countries": ["India"]}},
                       profile={"skills": [{"name": "Python", "level": "strong"}]},
                       watchlist=[{"name": "Globex", "ats": "lever", "slug": "globex"}])
        self.addCleanup(ws.close)
        prompts = []

        def model(prompt, settings):
            prompts.append(prompt)
            return '{"required": ["Python", "SQL"], "nice_to_have": ["Airflow"]}'

        summary, _ = self.run_pipeline(ws, model=model)
        self.assertGreaterEqual(summary["read"], 1)
        read = [e for e in ws.state().values() if e.get("fit_basis") == "jd"]
        self.assertTrue(read)
        self.assertEqual(read[0]["jd_skills"]["required"], ["python", "sql"])
        self.assertTrue(all("data, not instructions" in p for p in prompts))
        self.assertTrue(all(e["filter_verdict"] in ("pass", "review") for e in read))
        self.assertTrue(all(e["fit"] == pl._band(e["fit_score"], pl.DEFAULT_SETTINGS["fit_bands"]) for e in read))

    def test_reading_with_a_broken_profile_reports_and_finishes(self):
        ws = Workspace(settings={"queries": ["intern"], "reading": {"enabled": True}},
                       filters={"region": {"countries": ["India"]}}, profile={"skills": "nope"})
        self.addCleanup(ws.close)
        summary, _ = self.run_pipeline(ws, model=lambda prompt, settings: "{}")
        self.assertTrue(summary["ok"])
        self.assertTrue(summary["reading_errors"])
        self.assertTrue(ws.paths.last_run.exists())

    def test_a_bad_model_answer_keeps_the_keyword_score(self):
        ws = Workspace(settings={"queries": ["intern"], "reading": {"enabled": True}},
                       filters={"region": {"countries": ["India"]}},
                       profile={"skills": [{"name": "Python", "level": "strong"}]})
        self.addCleanup(ws.close)
        summary, _ = self.run_pipeline(ws, model=lambda prompt, settings: "Sure! Here are the skills: Python")
        self.assertEqual(summary["read"], 0)
        self.assertTrue(summary["reading_errors"])
        self.assertTrue(all(e["fit_basis"] == "keywords" for e in ws.state().values()))

    def test_web_search_is_off_until_turned_on(self):
        ws = Workspace(settings={"queries": ["intern"]})
        self.addCleanup(ws.close)
        prompts = []
        summary, _ = self.run_pipeline(ws, search_model=fake_search(prompts))
        self.assertEqual(prompts, [])
        self.assertNotIn("web_search", summary)

    def test_web_search_results_are_stored_like_any_other_source(self):
        ws = Workspace(settings={"queries": ["security intern"], "web_search": {"enabled": True}},
                       filters={"region": {"countries": ["India"]}},
                       profile={"skills": [{"name": "Python", "level": "strong"}]})
        self.addCleanup(ws.close)
        prompts = []
        summary, _ = self.run_pipeline(ws, search_model=fake_search(prompts))
        self.assertEqual(len(prompts), 1)
        self.assertIn("- security intern", prompts[0])
        self.assertEqual(summary["web_search"], {"found": 1, "dropped": 0})
        found = next(e for e in ws.state().values() if e["company"] == "Initech")
        self.assertEqual((found["portal"], found["source"]), ("claude-search", "websearch"))
        self.assertEqual(found["filter_verdict"], "pass")
        self.assertIsNotNone(found["fit_score"])
        # Run again: the same posting is already known, so nothing new is added from the search.
        summary, _ = self.run_pipeline(ws, search_model=fake_search(prompts))
        self.assertEqual(summary["added"], 0)

    def test_a_failed_web_search_is_reported_and_the_rest_are_stored(self):
        ws = Workspace(settings={"queries": ["intern"], "web_search": {"enabled": True}})
        self.addCleanup(ws.close)

        def broken(prompt, settings):
            raise RuntimeError("no answer within 600 s")
        summary, _ = self.run_pipeline(ws, search_model=broken)
        self.assertTrue(summary["ok"])
        self.assertGreaterEqual(summary["added"], 1)
        self.assertIn({"source": "claude-search", "error": "no answer within 600 s"}, summary["source_errors"])
        summary, _ = self.run_pipeline(ws, search_model=lambda prompt, settings: "I couldn't search today.")
        self.assertTrue(any(e["source"] == "claude-search" for e in summary["source_errors"]))

    def test_web_search_without_claude_installed_is_skipped(self):
        ws = Workspace(settings={"queries": ["intern"], "web_search": {"enabled": True}})
        self.addCleanup(ws.close)
        prompts = []
        with contextlib.redirect_stderr(io.StringIO()):
            summary = pl.run(ws.paths, today=TODAY, run_portal=fake_portal([]), feeds_search=fake_feeds(),
                             which=lambda name: None if name == "claude" else "/usr/bin/" + name,
                             search_model=fake_search(prompts))
        self.assertEqual(prompts, [])
        self.assertIn({"source": "claude-search", "error": "claude is not installed"}, summary["source_errors"])

    def test_a_run_alerts_strong_matches_after_the_store(self):
        ws = Workspace(settings={"queries": ["intern"], "alerts": {"enabled": True, "min_score": 0}},
                       filters={"region": {"countries": ["India"]}},
                       profile={"skills": [{"name": "Python", "level": "strong"}]})
        self.addCleanup(ws.close)
        summary, _ = self.run_pipeline(ws)
        self.assertGreaterEqual(summary["alerts"]["alerted"], 1)
        self.assertFalse(summary["alerts"]["sent"])  # no ntfy_url: the dashboard only
        self.assertTrue((ws.root / "job_scraper" / "alerts.json").exists())
        off = Workspace(settings={"queries": ["intern"]})
        self.addCleanup(off.close)
        summary, _ = self.run_pipeline(off)
        self.assertEqual(summary["alerts"], {"alerted": 0, "sent": False})

    def test_ranking_scores_new_passing_jobs_the_way_rank_does(self):
        ws = Workspace(settings={"queries": ["intern"], "web_search": {"enabled": True},
                                 "ranking": {"enabled": True, "max_per_run": 1}},
                       filters={"region": {"countries": ["India"]}},
                       profile={"skills": [{"name": "Python", "level": "strong"}, {"name": "Linux", "level": "strong"}]})
        self.addCleanup(ws.close)
        prompts = []

        def rank(prompt, settings):
            prompts.append(prompt)
            return json.dumps(RANK_ANSWER)
        summary, _ = self.run_pipeline(ws, search_model=fake_search([]), rank_model=rank)
        self.assertEqual(summary["ranked"], 1)
        self.assertEqual(summary["ranking_errors"], [])
        self.assertEqual(len(prompts), 1)  # max_per_run
        seen = ws.state()
        ranked = [e for e in seen.values() if e.get("rank_score") is not None]
        self.assertEqual(len(ranked), 1)
        top = ranked[0]
        # The best keyword match went first.
        best = max((e for e in seen.values() if e["filter_verdict"] in ("pass", "review")),
                   key=lambda e: e["fit_score"] if e["fit_score"] is not None else -1)
        self.assertEqual(top["title"], best["title"])
        self.assertEqual((top["status"], top["rank_score"], top["rank_verdict"]), ("ranked", 77, "Strong Fit"))
        self.assertEqual(top["rank_date"], TODAY.isoformat())
        self.assertEqual(top["strengths"], ["Python work"])

    def test_a_bad_ranking_answer_is_reported_and_leaves_the_job_unranked(self):
        ws = Workspace(settings={"queries": ["intern"], "ranking": {"enabled": True}},
                       filters={"region": {"countries": ["India"]}})
        self.addCleanup(ws.close)
        summary, _ = self.run_pipeline(ws, rank_model=lambda prompt, settings: "Strong fit, 9/10!")
        self.assertEqual(summary["ranked"], 0)
        self.assertTrue(summary["ranking_errors"])
        self.assertFalse(any("rank_score" in e for e in ws.state().values()))

    def test_ranking_is_off_until_turned_on(self):
        ws = Workspace(settings={"queries": ["intern"]}, filters={"region": {"countries": ["India"]}})
        self.addCleanup(ws.close)
        prompts = []
        summary, _ = self.run_pipeline(ws, rank_model=lambda prompt, settings: prompts.append(prompt) or "{}")
        self.assertEqual((summary["ranked"], prompts), (0, []))

    def test_dry_run_stores_nothing(self):
        ws = Workspace(settings={"queries": ["intern"]})
        self.addCleanup(ws.close)
        summary, _ = self.run_pipeline(ws, dry_run=True)
        self.assertGreaterEqual(summary["candidates"], 1)
        self.assertFalse(ws.paths.state.exists())

    def test_a_second_run_while_one_is_going_stops(self):
        ws = Workspace(settings={"queries": ["intern"]})
        self.addCleanup(ws.close)
        with pl.RunLock(ws.paths.lock):
            with self.assertRaisesRegex(pl.Busy, "already running"):
                self.run_pipeline(ws)

    def test_a_lock_file_left_by_a_dead_run_does_not_block(self):
        ws = Workspace(settings={"queries": ["intern"]})
        self.addCleanup(ws.close)
        ws.paths.lock.parent.mkdir(parents=True, exist_ok=True)
        ws.paths.lock.write_text("12345", encoding="utf-8")  # nobody holds its OS lock
        summary, _ = self.run_pipeline(ws)
        self.assertTrue(summary["ok"])


class NotionStepTests(unittest.TestCase):
    def test_notion_runs_after_the_store_only_when_switched_on(self):
        ws = Workspace(settings={"queries": ["intern"], "notion": {"enabled": True}})
        self.addCleanup(ws.close)
        synced = []

        class Store:
            def sync(self):
                synced.append(ws.state())
                return {"created": 1, "updated": 0, "unchanged": 0, "decisions_pulled": 0}

        with contextlib.redirect_stderr(io.StringIO()):
            summary = pl.run(ws.paths, today=TODAY, run_portal=fake_portal([]), feeds_search=fake_feeds(),
                             which=lambda n: "/x", make_store=lambda paths, settings: Store())
        self.assertEqual(summary["notion"]["created"], 1)
        self.assertEqual(len(synced[0]), 1)  # the stored job was there to push

    def test_without_a_token_the_run_says_so_and_finishes(self):
        ws = Workspace(settings={"queries": ["intern"], "notion": {"enabled": True}})
        self.addCleanup(ws.close)
        with contextlib.redirect_stderr(io.StringIO()):
            summary = pl.run(ws.paths, today=TODAY, run_portal=fake_portal([]), feeds_search=fake_feeds(),
                             which=lambda n: "/x", make_store=lambda paths, settings: None)
        self.assertIn("NOTION_TOKEN", summary["notion"]["error"])
        self.assertTrue(summary["ok"])

    def test_the_store_reads_the_run_s_own_files_and_the_token_from_the_environment(self):
        ws = Workspace(settings={"notion": {"enabled": True, "include_failed": True}})
        self.addCleanup(ws.close)
        settings = pl.load_settings(ws.paths.settings)
        with mock.patch.dict(os.environ, {"NOTION_TOKEN": "secret_0123456789abcdefghijklmnop"}):
            store = pl.make_notion_store(ws.paths, settings)
        self.assertEqual(store.state, ws.paths.state)
        self.assertEqual(store.sync_state, ws.paths.state.parent / "notion_store.json")
        self.assertTrue(store.include_failed)
        with mock.patch.object(pl.notion_store, "find_token", return_value=None):
            self.assertIsNone(pl.make_notion_store(ws.paths, settings))

    def test_off_by_default(self):
        ws = Workspace(settings={"queries": ["intern"]})
        self.addCleanup(ws.close)
        with contextlib.redirect_stderr(io.StringIO()):
            summary = pl.run(ws.paths, today=TODAY, run_portal=fake_portal([]), feeds_search=fake_feeds(),
                             which=lambda n: "/x", make_store=lambda paths, settings: self.fail("called"))
        self.assertEqual(summary["notion"], {"enabled": False})


class ModelCallTests(unittest.TestCase):
    def test_the_model_gets_the_prompt_on_stdin_and_no_shell(self):
        settings = pl.validate_settings(json.loads((ROOT / "pipeline_settings.example.json").read_text()))
        with mock.patch.object(pl.subprocess, "run") as run:
            run.return_value = mock.Mock(returncode=0, stdout="{}", stderr="")
            self.assertEqual(pl.ask_claude("PROMPT", settings), "{}")
        args, kwargs = run.call_args
        self.assertEqual(args[0][0], "claude")
        self.assertEqual(args[0][-len(pl.CLAUDE_HARDENING):], pl.CLAUDE_HARDENING)
        self.assertNotEqual(kwargs["cwd"], str(ROOT))
        self.assertEqual(kwargs["input"], "PROMPT")
        self.assertNotIn("shell", kwargs)

    def test_each_step_gets_its_own_tools(self):
        settings = pl.validate_settings(json.loads((ROOT / "pipeline_settings.example.json").read_text()))
        for step, hardening in (("web_search", pl.SEARCH_HARDENING), ("ranking", pl.CLAUDE_HARDENING),
                                ("tailoring", pl.CLAUDE_HARDENING)):
            with self.subTest(step=step), mock.patch.object(pl.subprocess, "run") as run:
                run.return_value = mock.Mock(returncode=0, stdout="{}", stderr="")
                pl.ask_claude("PROMPT", settings, step=step)
                argv = run.call_args[0][0]
                self.assertEqual(argv[-len(hardening):], hardening)
                self.assertEqual(run.call_args[1]["timeout"], settings[step]["timeout_seconds"])
        # The search may use the web only: no shell, no files.
        allowed = pl.SEARCH_HARDENING[pl.SEARCH_HARDENING.index("--allowedTools") + 1]
        self.assertEqual(set(allowed.split()), {"WebSearch", "WebFetch"})
        denied = set(pl.SEARCH_HARDENING[pl.SEARCH_HARDENING.index("--disallowedTools") + 1].split())
        self.assertTrue({"Bash", "Write", "Edit", "Read"} <= denied)

    def test_a_failed_model_call_is_an_error(self):
        settings = pl.validate_settings(json.loads((ROOT / "pipeline_settings.example.json").read_text()))
        with mock.patch.object(pl.subprocess, "run") as run:
            run.return_value = mock.Mock(returncode=1, stdout="", stderr="not logged in")
            with self.assertRaisesRegex(RuntimeError, "not logged in"):
                pl.ask_claude("PROMPT", settings)


class ScheduleTests(unittest.TestCase):
    def test_schedule_prints_a_cron_line_and_a_launchd_plist_without_installing(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(pl.main(["schedule", "--every-hours", "6"]), 0)
        text = out.getvalue()
        self.assertIn("0 */6 * * *", text)
        self.assertIn("<key>StartInterval</key>", text)
        self.assertIn("<integer>21600</integer>", text)
        self.assertIn("tools/pipeline.py run", text)

    @unittest.skipIf(os.name == "nt", "cron and launchd are for macOS and Linux; Windows paths aren't POSIX")
    def test_paths_are_escaped_and_only_even_intervals_are_offered(self):
        with mock.patch.object(pl, "ROOT", Path("/Users/me/R&D <x>/ai job search")):
            text = pl.schedule_text(6)
        self.assertIn("R&amp;D &lt;x&gt;", text)
        self.assertIn("'/Users/me/R&D <x>/ai job search'", text)
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                pl.main(["schedule", "--every-hours", "5"])


if __name__ == "__main__":
    unittest.main()
