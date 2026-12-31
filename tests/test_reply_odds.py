"""Reply odds learned from the user's own logged outcomes, by fit band."""

import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import reply_odds as ro  # noqa: E402

BANDS = {"high": 70, "medium": 40}
TODAY = date(2026, 12, 31)


def row(fit, status, when="2026-11-01"):
    return {"fit_rating": str(fit), "status": status, "date": when}


class ReplyOddsTests(unittest.TestCase):
    def test_what_counts_as_a_reply_and_what_is_left_out(self):
        rows = [row(80, "interview"), row(80, "offer declined"), row(50, "rejected"), row(50, "no response"),
                row(30, "applied", "2026-11-01"), row(30, "applied", "2026-12-20"), row(30, "drafted"),
                row(30, "withdrawn"), {"fit_rating": "", "status": "interview"}, row(20, "applied", "not a date")]
        got = ro.outcomes(rows, TODAY)
        self.assertEqual(got, [(80.0, True), (80.0, True), (50.0, False), (50.0, False), (30.0, False)])

    def test_too_few_applications_says_so_instead_of_a_number(self):
        learned = ro.model([row(80, "interview")] * 4, BANDS, TODAY)
        self.assertFalse(learned["ready"])
        self.assertIsNone(ro.odds_for(85, learned, BANDS))

    def test_bands_learn_from_their_own_data_pulled_toward_the_overall_rate(self):
        rows = [row(80, "interview")] * 6 + [row(80, "rejected")] * 2 + [row(30, "rejected")] * 8
        learned = ro.model(rows, BANDS, TODAY)
        self.assertTrue(learned["ready"])
        high, low = learned["bands"]["high"], learned["bands"]["low"]
        self.assertGreater(high["odds"], low["odds"])
        self.assertLess(high["odds"], 75)  # pulled toward the overall rate, not 6/8 raw
        self.assertGreater(low["odds"], 0)  # never a flat zero
        self.assertEqual(learned["bands"]["medium"]["odds"], learned["overall"])  # no data: the overall rate
        self.assertEqual(ro.odds_for(90, learned, BANDS)["band"], "high")


if __name__ == "__main__":
    unittest.main()
