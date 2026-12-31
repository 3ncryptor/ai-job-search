"""Strong-opportunity alerts: once per job, only for jobs that pass the user's rules."""

import io
import json
import sys
import tempfile
import unittest
import urllib.error
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import alerts  # noqa: E402

ON = {"enabled": True, "min_score": 70, "ntfy_url": "https://ntfy.sh/asha-jobs-7f3k2"}
SEEN = {
    "strong": {"title": "ML Intern", "company": "Globex", "url": "https://g.example/1", "filter_verdict": "pass",
               "fit_score": 85, "status": "new"},
    "ranked": {"title": "AI Intern", "company": "Initech", "url": "https://i.example/2", "filter_verdict": "pass",
               "fit_score": 40, "rank_score": 90, "status": "ranked"},
    "low_pay": {"title": "Dev Intern", "company": "Acme", "filter_verdict": "fail", "fit_score": 95, "status": "new"},
    "held": {"title": "Dev Intern 2", "company": "Acme", "filter_verdict": "review", "fit_score": 95},
    "weak": {"title": "QA Intern", "company": "Hooli", "filter_verdict": "pass", "fit_score": 50},
    "skipped": {"title": "Data Intern", "company": "Umbrella", "filter_verdict": "pass", "fit_score": 99,
                "user_decision": "skip"},
}


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class AlertTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "alerts.json"
        self.sent = []

    def opener(self, request, timeout):
        self.sent.append(request)
        return FakeResponse(b"{}")

    def test_only_passing_strong_unskipped_jobs_are_picked_best_first(self):
        picked = alerts.pick(SEEN, ON, set())
        self.assertEqual([a["key"] for a in picked], ["ranked", "strong"])  # a Claude rank beats the keywords
        self.assertEqual(picked[0]["score"], 90)

    def test_each_job_is_alerted_once_and_recorded(self):
        first = alerts.run(SEEN, ON, self.path, date(2026, 12, 31), self.opener)
        self.assertEqual((first["alerted"], first["sent"]), (2, True))
        again = alerts.run(SEEN, ON, self.path, date(2027, 1, 1), self.opener)
        self.assertEqual(again["alerted"], 0)
        self.assertEqual(len(self.sent), 1)
        stored = json.loads(self.path.read_text(encoding="utf-8"))["alerted"]
        self.assertEqual({a["key"] for a in stored}, {"strong", "ranked"})

    def test_the_message_carries_titles_scores_and_one_link_only(self):
        alerts.run(SEEN, ON, self.path, opener=self.opener)
        request = self.sent[0]
        body = request.data.decode("utf-8")
        self.assertIn("AI Intern at Initech (90)", body)
        self.assertEqual(request.get_header("Click"), "https://i.example/2")
        self.assertEqual(request.full_url, ON["ntfy_url"])
        self.assertEqual(request.get_method(), "POST")

    def test_off_means_nothing_happens(self):
        result = alerts.run(SEEN, {**ON, "enabled": False}, self.path, opener=self.opener)
        self.assertEqual(result, {"alerted": 0, "sent": False})
        self.assertFalse(self.path.exists())
        self.assertEqual(self.sent, [])

    def test_without_ntfy_the_alerts_still_reach_the_dashboard(self):
        result = alerts.run(SEEN, {**ON, "ntfy_url": ""}, self.path, opener=self.opener)
        self.assertEqual((result["alerted"], result["sent"]), (2, False))
        self.assertTrue(self.path.exists())

    def test_a_failed_send_is_reported_and_the_alerts_kept(self):
        def down(request, timeout):
            raise urllib.error.URLError("no route")
        result = alerts.run(SEEN, ON, self.path, opener=down)
        self.assertIn("could not reach ntfy.sh", result["error"])
        self.assertEqual(len(json.loads(self.path.read_text(encoding="utf-8"))["alerted"]), 2)

    def test_an_alert_ntfy_could_not_take_goes_out_with_the_next_run(self):
        def down(request, timeout):
            raise urllib.error.URLError("no route")
        alerts.run(SEEN, ON, self.path, opener=down, today=date(2026, 12, 1))
        result = alerts.run(SEEN, ON, self.path, opener=self.opener, today=date(2026, 12, 2))
        self.assertEqual((result["alerted"], result["sent"], result["resent"]), (0, True, 2))
        self.assertEqual(len(self.sent), 1)
        self.assertTrue(all(a["pushed"] for a in json.loads(self.path.read_text(encoding="utf-8"))["alerted"]))
        # Sent now, so a third run has nothing to send.
        self.assertEqual(alerts.run(SEEN, ON, self.path, opener=self.opener, today=date(2026, 12, 3))["sent"], False)

    def test_settings_are_checked(self):
        for bad in ({"ntfy_url": "http://ntfy.sh/topic123"}, {"ntfy_url": "https://ntfy.sh/a"},
                    {"ntfy_url": "https://ntfy.sh/x/../y"}, {"min_score": 101}, {"enabled": "yes"}, {"x": 1}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                alerts.validate_settings(bad)


if __name__ == "__main__":
    unittest.main()
