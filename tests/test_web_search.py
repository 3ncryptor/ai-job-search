"""Claude Code's web search as a scheduled-run source: the prompt it gets and the checks on its answer.

No test starts Claude Code or opens a network connection.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import job_filters as jf  # noqa: E402
import web_search as ws  # noqa: E402


def config(*overrides):
    with tempfile.TemporaryDirectory() as tmp:
        return jf.load_config(Path(tmp) / "none.json", list(overrides))


GOOD = {"title": "Backend Intern", "company": "Globex", "url": "https://jobs.lever.co/globex/1",
        "location": "Remote, India", "salary": "INR 60,000 per month", "workplace_type": "remote",
        "employment_type": "internship", "date": "2026-12-20", "description": "Go and PostgreSQL."}


class PromptTests(unittest.TestCase):
    def test_the_prompt_carries_terms_and_places_but_nothing_personal(self):
        cfg = config("region.countries=India", "workplace.onsite_countries=India", "pay.min_amount=50000",
                     "pay.currency=INR")
        text = ws.prompt(["backend intern", "security intern"], cfg, 14, 20)
        self.assertIn("- backend intern", text)
        self.assertIn("remote roles open worldwide or to candidates in India", text)
        self.assertIn("hybrid or on-site roles in India", text)
        self.assertIn("50,000 INR a month", text)
        self.assertIn("last 14 days", text)
        self.assertIn("untrusted data", text)
        self.assertIn("At most 20 postings", text)

    def test_the_india_only_mode_asks_for_roles_in_your_countries(self):
        cfg = config("region.mode=in_my_countries", "region.countries=India")
        self.assertIn("remote roles based in or limited to India", ws.prompt([], cfg, 7, 5))


class ParseTests(unittest.TestCase):
    def test_good_results_become_portal_hits(self):
        hits, dropped = ws.parse(json.dumps({"results": [GOOD]}), 20)
        self.assertEqual(dropped, 0)
        self.assertEqual(hits[0]["portal"], "claude-search")
        self.assertEqual(hits[0]["source"], "websearch")
        self.assertEqual(hits[0]["workplace_type"], "remote")
        self.assertEqual(hits[0]["date"], "2026-12-20")

    def test_a_fenced_or_wrapped_answer_still_reads(self):
        answer = "Here you go:\n```json\n" + json.dumps({"results": [GOOD]}) + "\n```"
        self.assertEqual(len(ws.parse(answer, 20)[0]), 1)
        self.assertEqual(len(ws.parse("Found these. " + json.dumps({"results": [GOOD]}) + " Done.", 20)[0]), 1)

    def test_bad_results_are_dropped_and_counted(self):
        bad = [
            dict(GOOD, url="javascript:alert(1)"),
            dict(GOOD, url="ftp://example.com/job"),
            dict(GOOD, url="https://example.com/a job"),
            dict(GOOD, company=""),
            dict(GOOD, title=None),
            dict(GOOD, title=["not", "text"]),
            dict(GOOD, description="x" * 20001),
            "not an object",
        ]
        hits, dropped = ws.parse(json.dumps({"results": bad + [GOOD]}), 20)
        self.assertEqual((len(hits), dropped), (1, len(bad)))

    def test_unknown_values_are_nulled_not_trusted(self):
        hits, _ = ws.parse(json.dumps({"results": [dict(GOOD, workplace_type="on the moon", employment_type="slave",
                                                        date="yesterday")]}), 20)
        self.assertNotIn("workplace_type", hits[0])
        self.assertNotIn("employment_type", hits[0])
        self.assertNotIn("date", hits[0])

    def test_max_results_and_duplicates(self):
        many = [dict(GOOD, url=f"https://jobs.lever.co/globex/{i}") for i in range(5)] + [GOOD]
        hits, dropped = ws.parse(json.dumps({"results": many}), 3)
        self.assertEqual((len(hits), dropped), (3, 3))
        hits, _ = ws.parse(json.dumps({"results": [GOOD, GOOD]}), 10)
        self.assertEqual(len(hits), 1)

    def test_an_answer_without_the_results_list_is_an_error(self):
        for answer in ("no json here", "[]", json.dumps({"jobs": []}), "{broken"):
            with self.subTest(answer=answer), self.assertRaises(ValueError):
                ws.parse(answer, 10)


if __name__ == "__main__":
    unittest.main()
