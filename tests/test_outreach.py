"""Cold emails, follow-ups and referral asks: drafts the user sends from their own mail app."""

import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import outreach  # noqa: E402

COLD = {"kind": "cold_email", "company": "Globex", "job_key": "globex_ml",
        "contact": {"name": "Dana Reyes", "role": "CTO", "email": "dana@globex.example",
                    "source": "https://globex.example/team"},
        "subject": "Python intern, LLM tools", "body": "Hi Dana,\n\nI build LLM tools.\n\nAsha",
        "company_site": "https://www.globex.example"}
DAY = date(2026, 12, 1)


class OutreachTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "job_scraper" / "outreach.json"

    def add(self, given=COLD, today=DAY):
        return outreach.add(self.path, json.loads(json.dumps(given)), today)

    def test_a_cold_email_is_stored_as_a_draft_with_its_source(self):
        item = self.add()
        self.assertEqual((item["status"], item["kind"], item["warnings"]), ("draft", "cold_email", []))
        self.assertRegex(item["id"], r"^[0-9a-f]{8}$")
        stored = outreach.load(self.path)["items"]
        self.assertEqual(stored[0]["contact"]["source"], "https://globex.example/team")

    def test_a_cold_email_needs_a_real_address_and_where_it_was_found(self):
        for change, fragment in (({"email": "dana at globex"}, "not an email address"),
                                 ({"email": ""}, "needs the address"),
                                 ({"source": ""}, "where you found the address"),
                                 ({"source": "http://globex.example/team"}, "where you found the address")):
            with self.subTest(change=change):
                given = json.loads(json.dumps(COLD))
                given["contact"].update(change)
                with self.assertRaisesRegex(ValueError, fragment):
                    self.add(given)

    def test_an_address_off_the_companys_domain_gets_a_warning(self):
        given = json.loads(json.dumps(COLD))
        given["contact"]["email"] = "dana.reyes@gmail.com"
        self.assertIn("gmail.com", self.add(given)["warnings"][0])

    def test_the_same_open_message_cant_be_added_twice(self):
        self.add()
        with self.assertRaisesRegex(ValueError, "already an open message"):
            self.add()

    def test_mark_sent_respects_the_daily_cap(self):
        first = self.add()
        second = self.add({**COLD, "job_key": "globex_other"})
        outreach.mark(self.path, first["id"], "sent", {"daily_cap": 1}, today=DAY)
        with self.assertRaisesRegex(ValueError, "daily_cap"):
            outreach.mark(self.path, second["id"], "sent", {"daily_cap": 1}, today=DAY)
        outreach.mark(self.path, second["id"], "sent", {"daily_cap": 1}, today=date(2026, 12, 2))
        with self.assertRaisesRegex(ValueError, "already sent"):
            outreach.mark(self.path, first["id"], "sent", today=DAY)

    def test_one_follow_up_a_week_later_and_none_after_a_reply(self):
        item = self.add()
        outreach.mark(self.path, item["id"], "sent", today=DAY)
        self.assertEqual(outreach.due(self.path, today=date(2026, 12, 7))["follow_ups"], [])
        due = outreach.due(self.path, today=date(2026, 12, 8), write=True)
        self.assertEqual(due["follow_ups"][0]["id"], item["id"])
        stored = outreach.load(self.path)["items"][0]
        self.assertEqual(len(stored["follow_ups"]), 1)
        self.assertTrue(stored["follow_ups"][0]["subject"].startswith("Re: "))
        self.assertIn("Dana", stored["follow_ups"][0]["body"])
        outreach.mark(self.path, item["id"], "sent", today=date(2026, 12, 9), follow_up=0)
        # max_follow_ups is 1: no second one, however long it has been.
        self.assertEqual(outreach.due(self.path, today=date(2027, 1, 30), write=True)["follow_ups"], [])
        other = self.add({**COLD, "job_key": "x"})
        outreach.mark(self.path, other["id"], "sent", today=DAY)
        outreach.mark(self.path, other["id"], "replied", today=date(2026, 12, 3))
        self.assertEqual(outreach.due(self.path, today=date(2026, 12, 20))["follow_ups"], [])

    def test_a_referral_ask_says_when_to_apply_anyway(self):
        ask = {"kind": "referral", "company": "Initech", "job_key": "initech_sde",
               "contact": {"name": "Sam", "email": "sam@initech.example"}, "deadline": "2026-12-05"}
        self.add(ask)
        self.assertEqual(outreach.due(self.path, today=DAY)["apply_anyway"], [])
        nudge = outreach.due(self.path, today=date(2026, 12, 3))["apply_anyway"]
        self.assertEqual((nudge[0]["job_key"], nudge[0]["days_left"]), ("initech_sde", 2))

    def test_a_referral_ask_can_take_its_deadline_from_the_lead(self):
        self.add({"kind": "referral", "company": "Initech", "job_key": "initech_sde",
                  "contact": {"name": "Sam"}})
        nudge = outreach.due(self.path, today=DAY, deadlines={"initech_sde": "2026-12-02"})["apply_anyway"]
        self.assertEqual(nudge[0]["days_left"], 1)

    def test_mailto_fills_the_draft_and_carries_nothing_else(self):
        item = self.add()
        link = outreach.mailto(item)
        parts = urlsplit(link)
        self.assertEqual((parts.scheme, parts.path), ("mailto", "dana@globex.example"))
        query = parse_qs(parts.query)
        self.assertEqual(query["subject"], [COLD["subject"]])
        self.assertEqual(query["body"], [COLD["body"]])
        self.assertIsNone(outreach.mailto({"contact": {"email": "x@y"}}))

    def test_view_offers_mail_links_only_for_drafts_and_only_when_asked(self):
        item = self.add()
        self.assertNotIn("mailto", outreach.view(self.path, today=DAY)["items"][0])  # the dashboard's view
        self.assertTrue(outreach.view(self.path, today=DAY, links=True)["items"][0]["mailto"])
        outreach.mark(self.path, item["id"], "sent", today=DAY)
        self.assertIsNone(outreach.view(self.path, today=DAY, links=True)["items"][0]["mailto"])

    def test_a_hand_edited_item_does_not_break_the_rest(self):
        good = self.add()
        outreach.mark(self.path, good["id"], "sent", today=DAY)
        doc = json.loads(self.path.read_text(encoding="utf-8"))
        doc["items"] += [
            "not an item",
            {"id": "aaaaaaaa", "kind": "cold_email", "status": "sent", "sent_on": "2026-12-01",
             "contact": "Dana", "follow_ups": ["oops"]},
            {"id": "bbbbbbbb", "kind": "referral", "status": "draft", "deadline": 20270101},
        ]
        self.path.write_text(json.dumps(doc), encoding="utf-8")
        shown = outreach.view(self.path, today=date(2026, 12, 20))
        self.assertEqual(len(shown["items"]), 3)
        self.assertEqual([f["id"] for f in shown["due"]["follow_ups"]], [good["id"]])

    def test_settings_are_checked(self):
        for bad in ({"daily_cap": 0}, {"max_follow_ups": 9}, {"nope": 1}, {"follow_up_after_days": True}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                outreach.validate_settings(bad)

    def test_an_unknown_id_is_not_found(self):
        for bad in ("deadbeef", "../x", None):
            with self.subTest(bad=bad), self.assertRaises(LookupError):
                outreach.mark(self.path, bad, "sent")


if __name__ == "__main__":
    unittest.main()
