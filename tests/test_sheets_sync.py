"""The optional one-way copy to Google Sheets: what goes, what never does, and how it's written."""

import csv
import io
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import sheets_sync  # noqa: E402

SHEET = "1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class SheetsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.state = root / "seen_jobs.json"
        self.state.write_text(json.dumps({"seen": {"k": {
            "title": "=HYPERLINK(\"https://evil.example\")", "company": "Globex", "url": "https://g.example/1",
            "description": "SECRET POSTING TEXT", "fit_score": 80, "filter_verdict": "pass",
            "filter_facts": {"pay": {"min": 50000, "max": 60000, "currency": "INR", "period": "month"},
                             "stage": "series_a", "yc": True}}}}), encoding="utf-8")
        self.tracker = root / "job_search_tracker.csv"
        self.tracker.write_text("date,company,role,status,notes\n2026-12-01,Globex,ML Intern,applied,private note\n",
                                encoding="utf-8")
        self.store = root / "outreach.json"
        self.store.write_text(json.dumps({"items": [{"id": "deadbeef", "kind": "cold_email", "company": "Globex",
                                                     "contact": {"name": "Dana", "email": "d@g.example"},
                                                     "body": "PRIVATE EMAIL BODY", "status": "sent",
                                                     "follow_ups": [{"sent_on": "2026-12-08"}]}]}),
                              encoding="utf-8")
        self.data = sheets_sync.tables(self.state, self.tracker, self.store, root / "no-filters.json")

    def test_three_tables_with_headers_and_no_private_text(self):
        self.assertEqual(sorted(self.data), ["Applications", "Leads", "Outreach"])
        flat = json.dumps(self.data)
        for private in ("SECRET POSTING TEXT", "PRIVATE EMAIL BODY", "private note"):
            self.assertNotIn(private, flat)
        lead = dict(zip(self.data["Leads"][0], self.data["Leads"][1], strict=True))
        self.assertEqual(lead["pay"], "INR 50,000-60,000 / month")
        self.assertEqual(lead["company_quality"], "65")
        out = dict(zip(self.data["Outreach"][0], self.data["Outreach"][1], strict=True))
        self.assertEqual(out["follow_ups_sent"], "1")

    def test_a_cell_that_would_be_a_formula_is_text(self):
        lead = dict(zip(self.data["Leads"][0], self.data["Leads"][1], strict=True))
        self.assertTrue(lead["title"].startswith("'="))
        self.assertEqual(sheets_sync.safe("-1+1"), "'-1+1")
        self.assertEqual(sheets_sync.safe("two\nlines"), "two lines")

    def test_export_writes_csv_files(self):
        out = Path(self.tmp.name) / "sheets"
        written = sheets_sync.export(out, self.data)
        self.assertEqual(len(written), 3)
        with (out / "applications.csv").open(encoding="utf-8") as fh:
            rows = list(csv.reader(fh))
        self.assertEqual(rows[1][:2], ["2026-12-01", "Globex"])

    def test_push_clears_then_writes_each_tab_with_the_token(self):
        calls = []

        def opener(request, timeout):
            calls.append((request.get_method(), request.full_url, request.get_header("Authorization"),
                          json.loads(request.data)))
            return FakeResponse(b"{}")
        counts = sheets_sync.push(SHEET, self.data, "tok", opener)
        self.assertEqual(counts, {"Leads": 1, "Applications": 1, "Outreach": 1})
        self.assertEqual(len(calls), 6)
        self.assertTrue(calls[0][1].endswith("/values/Leads:clear"))
        self.assertEqual(calls[1][0], "PUT")
        self.assertIn("valueInputOption=RAW", calls[1][1])  # values, never formulas
        self.assertEqual(calls[1][2], "Bearer tok")
        self.assertEqual(calls[1][3]["values"][0], sheets_sync.LEAD_COLUMNS)
        # RAW never runs a formula, so the CSV's guard quote is left off what the sheet shows.
        title = calls[1][3]["values"][1][sheets_sync.LEAD_COLUMNS.index("title")]
        self.assertTrue(title.startswith("="), title)

    def test_push_refuses_bad_input_and_explains_errors(self):
        with self.assertRaisesRegex(ValueError, "spreadsheet id"):
            sheets_sync.push("../x", self.data, "tok")
        with self.assertRaisesRegex(ValueError, "GOOGLE_SHEETS_TOKEN"):
            sheets_sync.push(SHEET, self.data, "")

        def expired(request, timeout):
            raise urllib.error.HTTPError(request.full_url, 401, "x", {}, None)
        with self.assertRaisesRegex(ValueError, "expired"):
            sheets_sync.push(SHEET, self.data, "tok", expired)


if __name__ == "__main__":
    unittest.main()
