"""One-tap apply: a tracker row like /apply's, never a submission."""

import csv
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import applications as apps  # noqa: E402

TODAY = date(2026, 12, 31)
LEAD = {"title": "ML Intern, Platform", "company": "Globex, Inc.", "url": "https://jobs.lever.co/globex/1",
        "portal": "company-feeds", "filter_verdict": "pass", "fit_score": 82, "deadline": "2027-01-20",
        "filter_facts": {"role_type": "internship"}}


class ApplyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.state = self.root / "job_scraper" / "seen_jobs.json"
        self.state.parent.mkdir()
        self.tracker = self.root / "job_search_tracker.csv"
        self.cv_base = self.root / "cv" / "persona"
        self.save({"lead": LEAD})

    def save(self, seen):
        self.state.write_text(json.dumps({"seen": seen}), encoding="utf-8")

    def build_cv(self, entry=LEAD, name="cv.pdf"):
        folder = apps.persona_cv.out_dir_for(entry, self.cv_base)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(b"%PDF-1.4\n")

    def prepare(self, key="lead", **kwargs):
        return apps.prepare(key, state=self.state, tracker=self.tracker, cv_base=self.cv_base, root=self.root,
                            today=TODAY, **kwargs)

    def rows(self):
        with self.tracker.open(encoding="utf-8", newline="") as fh:
            return list(csv.DictReader(fh))

    def test_a_reviewed_lead_with_its_cv_becomes_a_drafted_row(self):
        self.build_cv()
        result = self.prepare()
        self.assertEqual(result["apply_url"], LEAD["url"])
        self.assertEqual(result["recorded"], "added")
        [row] = self.rows()
        self.assertEqual(row["status"], "drafted")
        self.assertEqual(row["date"], "2026-12-31")
        self.assertEqual(row["company"], "Globex Inc.")  # no comma, so the row is never quoted
        self.assertEqual(row["role"], "ML Intern Platform")
        self.assertEqual(row["fit_rating"], "82")
        self.assertEqual(row["cv_file"], "cv/persona/globex_inc_ml_intern_platform/cv.pdf")
        self.assertEqual((row["channel"], row["role_type"], row["deadline"]), ("online", "internship", "2027-01-20"))
        self.assertNotIn('"', self.tracker.read_text(encoding="utf-8"))

    def test_quotes_and_commas_in_a_title_or_link_never_quote_the_row(self):
        lead = {**LEAD, "title": 'Engineer "AI"', "url": "https://jobs.test/a?ids=1,2"}
        self.save({"lead": lead})
        self.build_cv(lead)
        self.prepare()
        self.assertNotIn('"', self.tracker.read_text(encoding="utf-8"))
        [row] = self.rows()
        self.assertEqual(row["role"], "Engineer 'AI'")
        self.assertEqual(row["source"], "https://jobs.test/a?ids=1%2C2")

    def test_without_a_cv_nothing_is_recorded(self):
        with self.assertRaisesRegex(ValueError, "build the CV"):
            self.prepare()
        self.assertFalse(self.tracker.exists())

    def test_a_cv_that_breaks_the_layout_rules_is_refused(self):
        self.build_cv()
        folder = apps.persona_cv.out_dir_for(LEAD, self.cv_base)
        layout = {"measured": True, "ok": False, "pages": 2,
                  "problems": [{"where": "pages", "why": "it runs to 2 pages; 1 at most"}]}
        (folder / "cv.json").write_text(json.dumps({"layout": layout}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "runs to 2 pages"):
            self.prepare()
        self.assertFalse(self.tracker.exists())
        layout.update(ok=True, problems=[])
        (folder / "cv.json").write_text(json.dumps({"layout": layout}), encoding="utf-8")
        self.assertEqual(self.prepare()["recorded"], "added")

    def test_a_lead_your_filters_failed_is_refused(self):
        self.save({"lead": {**LEAD, "filter_verdict": "fail", "filter_reasons": ["pay below your floor"]}})
        self.build_cv()
        with self.assertRaisesRegex(ValueError, "pay below your floor"):
            self.prepare()

    def test_a_held_lead_needs_a_second_tap(self):
        self.save({"lead": {**LEAD, "filter_verdict": "review", "filter_reasons": ["no pay listed"]}})
        self.build_cv()
        first = self.prepare()
        self.assertTrue(first["needs_confirmation"])
        self.assertIn("no pay listed", first["why"])
        self.assertFalse(self.tracker.exists())
        self.assertEqual(self.prepare(confirm_review=True)["status"], "drafted")

    def test_a_second_tap_updates_the_open_row_and_never_moves_it_back(self):
        self.build_cv()
        self.prepare()
        apps.mark_applied("lead", state=self.state, tracker=self.tracker, today=date(2027, 1, 2))
        self.assertEqual(self.prepare()["recorded"], "updated")
        [row] = self.rows()
        self.assertEqual((row["status"], row["date"]), ("applied", "2027-01-02"))

    def test_a_closed_application_keeps_its_row_and_a_new_one_is_added(self):
        self.tracker.write_text(",".join(apps.HEADER) + "\n"
                                "2026-01-01,Globex Inc.,,ML Intern Platform,,,rejected,,,,,,,\n", encoding="utf-8")
        self.build_cv()
        self.prepare()
        self.assertEqual([r["status"] for r in self.rows()], ["rejected", "drafted"])

    def test_an_old_tracker_without_deadline_gets_the_column_and_keeps_its_rows(self):
        old = ",".join(apps.HEADER[:-1])
        self.tracker.write_text(old + "\n2026-01-01,Acme,,Dev,,,applied,,,,,,\n", encoding="utf-8")
        self.build_cv()
        self.prepare()
        rows = self.rows()
        self.assertEqual(rows[0]["company"], "Acme")
        self.assertEqual(rows[1]["deadline"], "2027-01-20")

    def test_applied_moves_only_a_drafted_row(self):
        self.build_cv(name="cv.html")
        self.prepare()
        first = apps.mark_applied("lead", state=self.state, tracker=self.tracker, today=TODAY)
        again = apps.mark_applied("lead", state=self.state, tracker=self.tracker, today=TODAY)
        self.assertEqual((first["changed"], again["changed"]), (True, False))
        self.assertEqual(self.rows()[0]["status"], "applied")

    def test_applied_before_apply_is_explained(self):
        with self.assertRaisesRegex(ValueError, "press Apply first"):
            apps.mark_applied("lead", state=self.state, tracker=self.tracker)

    def test_an_unknown_lead_or_a_missing_link_is_refused(self):
        with self.assertRaises(LookupError):
            self.prepare("nope")
        self.save({"lead": {**LEAD, "url": "javascript:alert(1)"}})
        self.build_cv()
        with self.assertRaisesRegex(ValueError, "no link"):
            self.prepare()


if __name__ == "__main__":
    unittest.main()
