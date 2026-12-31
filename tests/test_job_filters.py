"""User-set filters: each user's own values, one verdict and remote label per posting."""

import argparse
import contextlib
import io
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import job_filters as jf  # noqa: E402
import rank_state  # noqa: E402
import scrape_state  # noqa: E402

TODAY = date(2026, 12, 15)


def config(*overrides):
    with tempfile.TemporaryDirectory() as tmp:
        return jf.load_config(Path(tmp) / "none.json", list(overrides))


def verdict(job, *overrides):
    return jf.screen(job, config(*overrides), TODAY)


class ConfigTests(unittest.TestCase):
    def test_defaults_are_neutral(self):
        cfg = config()
        self.assertIsNone(cfg["pay"]["min_amount"])
        self.assertEqual(cfg["region"]["countries"], [])
        self.assertEqual(cfg["role"]["types"], [])
        self.assertIsNone(cfg["timezone"]["home_utc_offset"])

    def test_example_file_matches_the_defaults(self):
        example = json.loads((ROOT / "job_filters.example.json").read_text(encoding="utf-8"))
        example.pop("_comment")
        self.assertEqual(example, jf.DEFAULTS)

    def test_overrides_parse_lists_numbers_and_booleans(self):
        cfg = config("role.types=internship,freelance", "pay.min_amount=50000", "region.allow_region_locked=true")
        self.assertEqual(cfg["role"]["types"], ["internship", "freelance"])
        self.assertEqual(cfg["pay"]["min_amount"], 50000)
        self.assertIs(cfg["region"]["allow_region_locked"], True)

    def test_a_country_code_is_refused_with_the_fix(self):
        with self.assertRaisesRegex(ValueError, "'IN' looks like a country code"):
            config('region.countries=["IN"]')
        self.assertEqual(jf.validate(config('region.countries=["US", "UK", "India"]')), [])

    def test_unknown_or_invalid_settings_are_refused(self):
        with self.assertRaisesRegex(ValueError, "unknown filter setting"):
            config("pay.floor=10")
        with self.assertRaisesRegex(ValueError, "role.types"):
            config("role.types=astronaut")
        with self.assertRaisesRegex(ValueError, "pay.currency"):
            config("pay.currency=XYZ")

    def test_user_file_merges_over_defaults_and_set_saves(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "job_filters.json"
            path.write_text(json.dumps({"pay": {"min_amount": 900, "rates_to_usd": {"BRL": 0.2}}}), encoding="utf-8")
            cfg = jf.load_config(path)
            self.assertEqual(cfg["pay"]["min_amount"], 900)
            self.assertEqual(cfg["pay"]["rates_to_usd"]["BRL"], 0.2)
            self.assertIn("INR", cfg["pay"]["rates_to_usd"])
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(jf.main(["set", "--config", str(path), "pay.currency=BRL"]), 0)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["pay"]["currency"], "BRL")


class RemoteLabelTests(unittest.TestCase):
    def test_worldwide_remote_is_open(self):
        r = verdict({"title": "Data Intern", "location": "Remote", "description": "Work from anywhere."})
        self.assertEqual((r["filter_verdict"], r["remote_label"]), ("pass", "remote_open"))

    def test_region_locked_remote_fails_unless_allowed(self):
        job = {"title": "ML Intern", "location": "Remote (US only)"}
        self.assertEqual(verdict(job)["remote_label"], "remote_region_locked")
        self.assertEqual(verdict(job)["filter_verdict"], "fail")
        self.assertEqual(verdict(job, "region.allow_region_locked=true")["filter_verdict"], "pass")
        self.assertEqual(verdict(job, "region.countries=United States")["remote_label"], "remote_open")

    def test_region_words_cover_their_countries(self):
        job = {"title": "Intern", "location": "Remote - APAC"}
        self.assertEqual(verdict(job, "region.countries=India")["remote_label"], "remote_open")
        self.assertEqual(verdict(job, "region.countries=Germany")["remote_label"], "remote_region_locked")

    def test_hybrid_is_dropped_unless_city_excepted(self):
        job = {"title": "Engineer", "location": "London", "description": "Hybrid, 3 days in office."}
        self.assertEqual(verdict(job)["remote_label"], "hybrid_onsite")
        self.assertEqual(verdict(job)["filter_verdict"], "fail")
        self.assertEqual(verdict(job, "workplace.onsite_cities=London")["filter_verdict"], "pass")

    def test_unknown_is_held_for_review_not_guessed(self):
        r = verdict({"title": "Intern", "location": "Toronto", "description": "Great team."})
        self.assertEqual((r["filter_verdict"], r["remote_label"]), ("review", "unknown"))

    def test_remote_without_a_region_is_held_not_assumed_worldwide(self):
        r = verdict({"title": "Intern", "location": "Remote", "description": "Python internship."})
        self.assertEqual((r["filter_verdict"], r["remote_label"]), ("review", "unknown"))
        self.assertIn("region: remote, but the posting doesn't say where it hires", r["filter_reasons"])
        self.assertEqual(verdict({"title": "Intern", "location": "Remote"}, "region.mode=anywhere")["remote_label"],
                         "remote_open")

    def test_in_my_countries_keeps_only_roles_that_name_your_countries(self):
        india_only = ("region.mode=in_my_countries", "region.countries=India", "workplace.onsite_countries=India")
        worldwide = {"title": "Intern", "location": "Remote", "description": "Work from anywhere."}
        in_india = {"title": "Intern", "location": "Remote, India"}
        onsite = {"title": "Intern", "location": "Pune", "workplace_type": "onsite"}
        locked = {"title": "Intern", "location": "Remote (US only)"}
        r = verdict(worldwide, *india_only)
        self.assertEqual(r["filter_verdict"], "fail")
        self.assertIn("region: remote and open worldwide, and you've chosen roles in your countries only",
                      r["filter_reasons"])
        self.assertEqual(verdict(in_india, *india_only)["filter_verdict"], "pass")
        self.assertEqual(verdict(onsite, *india_only)["filter_verdict"], "pass")
        self.assertEqual(verdict(locked, *india_only)["filter_verdict"], "fail")
        # The same jobs with the worldwide mode: the worldwide role comes back, the US-only one stays out.
        open_mode = ("region.mode=open_to_me", "region.countries=India", "workplace.onsite_countries=India")
        self.assertEqual(verdict(worldwide, *open_mode)["filter_verdict"], "pass")
        self.assertEqual(verdict(locked, *open_mode)["filter_verdict"], "fail")

    def test_in_my_countries_needs_a_country(self):
        with self.assertRaisesRegex(ValueError, "needs at least one country"):
            config("region.mode=in_my_countries")
        with self.assertRaisesRegex(ValueError, "region.mode must be one of"):
            config("region.mode=india")

    def test_structured_workplace_field_wins(self):
        r = verdict({"title": "AI Intern", "location": "Bengaluru, India", "workplace_type": "Remote"},
                    "region.countries=India")
        self.assertEqual(r["remote_label"], "remote_open")


class PayTests(unittest.TestCase):
    def facts(self, text, **job):
        return jf.extract_facts({"title": "x", "description": text, **job})["pay"]

    def test_formats(self):
        self.assertEqual(self.facts("Stipend ₹40,000 per month"), {"min": 40000, "max": 40000, "currency": "INR", "period": "month"})
        self.assertEqual(self.facts("Salary $60-80k/yr")["max"], 80000)
        self.assertEqual(self.facts("Salary 2000 EUR monthly")["currency"], "EUR")
        self.assertEqual(self.facts("Rate: $40/hour")["period"], "hour")
        self.assertEqual(self.facts("", salary="6 LPA"), {"min": 600000, "max": 600000, "currency": "INR", "period": "year"})

    def test_lpa_stays_yearly_next_to_the_word_stipend(self):
        # LPA means lakh per annum. A "stipend" note after it must not turn it into lakh a month,
        # or a 1-2 lakh a year internship would clear a 50,000 a month floor.
        yearly = {"min": 100000, "max": 200000, "currency": "INR", "period": "year"}
        self.assertEqual(self.facts("", salary="₹1 - 2 LPA (stipend to be confirmed)"), yearly)
        self.assertEqual(self.facts("Stipend: 1-2 LPA"), yearly)
        # A lakh figure said to be monthly stays monthly.
        self.assertEqual(self.facts("", salary="Rs 1 - 2 lakh per month")["period"], "month")

    def test_rescreen_counts_a_new_reason_even_when_the_verdict_stays(self):
        cfg = config("pay.min_amount=40000", "pay.currency=INR")
        facts = jf.extract_facts({"title": "AI Intern", "description": "Remote worldwide. Stipend INR 600,000 a year."})
        entry = {"filter_facts": facts, **jf.evaluate(facts, cfg, TODAY)}
        entry["filter_reasons"] = ["pay: up to about 49,999 INR a month"]  # as an older version wrote it
        counts = jf.rescreen({"a": entry}, cfg, TODAY)
        self.assertEqual((counts["changed"], counts["updated"]), (0, 1))
        self.assertTrue(any("50,000" in r for r in entry["filter_reasons"]), entry["filter_reasons"])

    def test_a_yearly_stipend_at_exactly_your_monthly_floor_passes(self):
        job = {"title": "AI Intern", "description": "Remote, open worldwide. Stipend INR 480,000 a year."}
        self.assertEqual(jf.extract_facts(job)["pay"]["period"], "year")  # "a year" beats "Stipend" before it
        self.assertEqual(verdict(job, "pay.min_amount=40000", "pay.currency=INR")["filter_verdict"], "pass")
        under = {**job, "description": "Remote, open worldwide. Stipend INR 470,000 a year."}
        self.assertEqual(verdict(under, "pay.min_amount=40000", "pay.currency=INR")["filter_verdict"], "fail")

    def test_pay_in_my_terms_converts_currency_and_period(self):
        cfg = config("pay.currency=INR", "pay.period=month")
        usd_hour = self.facts("Stipend $20 per hour")
        mine = jf.pay_in_my_terms(usd_hour, cfg)
        self.assertEqual((mine["currency"], mine["period"]), ("INR", "month"))
        # 20 USD an hour, 2080 / 12 hours a month, 1 USD = 1 / 0.012 INR with the default rates.
        self.assertEqual(mine["max"], round(20 * 2080 / 12 / 0.012))
        same = jf.pay_in_my_terms(self.facts("Stipend ₹40,000 - ₹60,000 per month"), cfg)
        self.assertEqual((same["min"], same["max"]), (40000, 60000))
        self.assertIsNone(jf.pay_in_my_terms(None, cfg))
        self.assertIsNone(jf.pay_in_my_terms({"min": 5, "max": 5, "currency": "XYZ", "period": "month"}, cfg))
        self.assertIsNone(jf.pay_in_my_terms({"min": 5, "max": 5, "currency": "INR", "period": None}, cfg))

    def test_funding_figures_are_not_pay(self):
        self.assertIsNone(self.facts("We raised $10M in our seed round."))

    def test_floor_converts_currency_and_period(self):
        job = {"title": "Intern", "location": "Remote (worldwide)", "description": "Stipend $1,000 per month"}
        floor = ("pay.currency=INR", "pay.period=month")
        self.assertEqual(verdict(job, *floor, "pay.min_amount=50000")["filter_verdict"], "pass")   # about 83,000 INR
        self.assertEqual(verdict(job, *floor, "pay.min_amount=100000")["filter_verdict"], "fail")
        yearly = {"title": "Intern", "location": "Remote (worldwide)", "salary": "$30,000 a year"}
        self.assertEqual(verdict(yearly, *floor, "pay.min_amount=200000")["filter_verdict"], "pass")  # 2,500 USD a month

    def test_unlisted_pay_is_kept_or_held(self):
        job = {"title": "Intern", "location": "Remote (worldwide)"}
        self.assertEqual(verdict(job, "pay.min_amount=1000")["filter_verdict"], "pass")
        held = verdict(job, "pay.min_amount=1000", "pay.keep_unlisted=false", 'review_when_unknown=["region","pay"]')
        self.assertEqual(held["filter_verdict"], "review")
        dropped = verdict(job, "pay.min_amount=1000", "pay.keep_unlisted=false")
        self.assertEqual(dropped["filter_verdict"], "fail")

    def test_partial_stored_pay_never_crashes(self):
        # Facts edited by hand or written by an older version may lack a max or a period.
        cfg = config("pay.min_amount=1000")
        remote = {"workplace": "remote", "remote_scope": "worldwide"}
        only_min = {**remote, "pay": {"min": 2000, "max": None, "currency": "USD", "period": "month"}}
        self.assertEqual(jf.evaluate(only_min, cfg, TODAY)["filter_verdict"], "pass")
        no_period = {**remote, "pay": {"min": 2000, "max": 2000, "currency": "USD", "period": None}}
        held = jf.evaluate(no_period, config("pay.min_amount=1000", 'review_when_unknown=["pay"]'), TODAY)
        self.assertEqual(held["filter_verdict"], "review")
        self.assertIn("pay: pay listed without a period", held["filter_reasons"])


class CompanyQualityTests(unittest.TestCase):
    LOW = {"title": "ML Intern", "company": "Google", "location": "Remote, worldwide",
           "description": "Remote worldwide. Stipend INR 20,000 per month."}

    def cfg(self, *extra):
        return config("pay.currency=INR", "pay.min_amount=40000", *extra)

    def test_quality_comes_from_your_tier_then_the_stage_and_yc(self):
        cfg = self.cfg()
        cfg["company"]["tiers"] = {"Google LLC": "strong", "google": "top"}
        self.assertEqual(jf.company_quality({"company": "Google"}, cfg)[0], 90)
        self.assertEqual(jf.company_quality({"company": "Acme", "stage": "series_a", "yc": True}, cfg)[0], 65)
        self.assertEqual(jf.company_quality({"company": "Acme", "yc": True}, cfg)[0], 55)
        self.assertIsNone(jf.company_quality({"company": "Acme"}, cfg)[0])

    def test_below_the_floor_fails_unless_the_exception_is_on(self):
        self.assertEqual(jf.screen(self.LOW, self.cfg(), TODAY)["filter_verdict"], "fail")
        cfg = self.cfg("pay.quality_exception_at=80")
        cfg["company"]["tiers"] = {"Google": "top"}
        result = jf.screen(self.LOW, cfg, TODAY)
        self.assertEqual(result["filter_verdict"], "review")  # held for you, never passed
        self.assertTrue(any("company quality is 90" in r for r in result["filter_reasons"]))

    def test_a_weak_or_unknown_company_below_the_floor_still_fails(self):
        cfg = self.cfg("pay.quality_exception_at=80")
        self.assertEqual(jf.screen(self.LOW, cfg, TODAY)["filter_verdict"], "fail")
        cfg["company"]["tiers"] = {"Google": "weak"}
        self.assertEqual(jf.screen(self.LOW, cfg, TODAY)["filter_verdict"], "fail")

    def test_another_failed_filter_still_fails_the_job(self):
        cfg = self.cfg("pay.quality_exception_at=80", "role.types=full_time")
        cfg["company"]["tiers"] = {"Google": "top"}
        self.assertEqual(jf.screen(self.LOW, cfg, TODAY)["filter_verdict"], "fail")

    def test_rescreen_uses_the_entrys_company_for_facts_stored_before_it(self):
        entry = {"company": "Google", **jf.screen(self.LOW, self.cfg(), TODAY)}
        entry["filter_facts"].pop("company")
        cfg = self.cfg("pay.quality_exception_at=80")
        cfg["company"]["tiers"] = {"Google": "top"}
        jf.rescreen({"k": entry}, cfg, TODAY)
        self.assertEqual(entry["filter_verdict"], "review")
        self.assertNotIn("company", entry["filter_facts"])  # the stored facts are left as they were

    def test_bad_tiers_and_thresholds_are_refused(self):
        with self.assertRaisesRegex(ValueError, "quality_exception_at"):
            config("pay.quality_exception_at=101")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "job_filters.json"
            path.write_text(json.dumps({"company": {"tiers": {"Google": "legendary"}}}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "company.tiers"):
                jf.load_config(path)


class OtherFilterTests(unittest.TestCase):
    def test_timezone_overlap(self):
        job = {"title": "Dev", "location": "Remote (worldwide)", "description": "Core hours in EST."}
        home = ("timezone.home_utc_offset=5.5",)
        self.assertEqual(verdict(job, *home, "timezone.min_overlap_hours=1")["filter_verdict"], "fail")
        cet = {"title": "Dev", "location": "Remote (worldwide)", "description": "Team on UTC+1."}
        self.assertEqual(verdict(cet, *home, "timezone.min_overlap_hours=3")["filter_verdict"], "pass")

    def test_role_type_duration_company_skills_age_and_apply(self):
        job = {"title": "ML Intern", "location": "Remote (worldwide)", "posted_date": "2026-12-01",
               "url": "https://jobs.ashbyhq.com/acme/1",
               "description": "A 6-month internship at a YC W24 company. Python and PyTorch."}
        ok = ("role.types=internship", "role.max_duration_months=6", "company.yc_only=true",
              "skills.keywords=python,pytorch,rust", "skills.min_matches=2", "posting.max_age_days=30",
              "apply.methods=form")
        self.assertEqual(verdict(job, *ok)["filter_verdict"], "pass")
        for bad in (("role.types=freelance",), ("role.max_duration_months=3",),
                    ("skills.keywords=python,pytorch,rust", "skills.min_matches=3"),
                    ("posting.max_age_days=7",), ("apply.methods=email",), ("company.stages=series_b",)):
            self.assertEqual(verdict(job, *bad)["filter_verdict"], "fail", bad)

    def test_onsite_countries_allow_hybrid_or_onsite_anywhere_in_that_country(self):
        allow = ("workplace.onsite_countries=India",)
        for location in ("Bengaluru, Karnataka, India", "Gurugram", "Bangalore", "Hyderabad, Telangana", "Pune"):
            with self.subTest(location=location):
                job = {"title": "SWE Intern", "location": location, "workplace_type": "hybrid"}
                self.assertEqual(verdict(job, *allow)["filter_verdict"], "pass")
        for location in ("Berlin, Germany", "San Francisco, CA"):
            with self.subTest(location=location):
                job = {"title": "SWE Intern", "location": location, "workplace_type": "onsite"}
                self.assertEqual(verdict(job, *allow)["filter_verdict"], "fail")

    def test_region_words_and_shared_city_names_do_not_put_a_job_in_your_country(self):
        allow = ("workplace.onsite_countries=India",)
        for location in ("Singapore (APAC)", "Tokyo, Asia", "Hyderabad, Sindh, Pakistan"):
            with self.subTest(location=location):
                job = {"title": "SWE Intern", "location": location, "workplace_type": "hybrid"}
                self.assertEqual(verdict(job, *allow)["filter_verdict"], "fail")
        self.assertEqual(jf.location_countries("Hyderabad"), {"india"})
        self.assertEqual(jf.location_countries("Chennai or Singapore"), {"india", "singapore"})
        self.assertEqual(jf.location_countries("Join us in Pune"), {"india"})
        self.assertEqual(jf.location_countries("Austin, TX, US"), {"united states"})
        self.assertEqual(jf.location_countries("London, U.K. / Bengaluru"), {"united kingdom", "india"})

    def test_your_own_cities_extend_the_built_in_table(self):
        job = {"title": "SWE Intern", "location": "Mysuru", "workplace_type": "onsite"}
        self.assertEqual(verdict(job, "workplace.onsite_countries=India")["filter_verdict"], "fail")
        self.assertEqual(verdict(job, "workplace.onsite_countries=India",
                                 'workplace.city_countries={"Mysuru": "India"}')["filter_verdict"], "pass")
        with self.assertRaisesRegex(ValueError, "workplace.city_countries"):
            config('workplace.city_countries={"Mysuru": 5}')

    def test_onsite_countries_never_widen_remote_region_rules(self):
        job = {"title": "Intern", "location": "Remote (US only)", "workplace_type": "remote"}
        self.assertEqual(verdict(job, "workplace.onsite_countries=India", "region.countries=India")["filter_verdict"],
                         "fail")

    def test_a_country_floor_applies_to_postings_in_that_country(self):
        floors = ("region.countries=India", "pay.currency=INR", "pay.min_amount=60000",
                  'pay.floors_by_country={"India": 30000}')
        india = {"title": "Intern", "location": "Remote - India", "workplace_type": "remote",
                 "salary": "INR 35,000 per month"}
        abroad = {"title": "Intern", "location": "Remote (worldwide)", "workplace_type": "remote",
                  "salary": "INR 35,000 per month"}
        self.assertEqual(verdict(india, *floors)["filter_verdict"], "pass")
        result = verdict(abroad, *floors)
        self.assertEqual(result["filter_verdict"], "fail")
        india_reason = next(r for r in verdict(india, *floors)["filter_reasons"] if "floor" in r)
        self.assertIn("India", india_reason)
        apac = dict(abroad, location="Remote (APAC)")
        self.assertEqual(verdict(apac, *floors, "region.allow_region_locked=true")["filter_verdict"], "fail")

    def test_a_country_floor_works_without_a_default_floor(self):
        floors = ("pay.currency=INR", 'pay.floors_by_country={"India": 30000}')
        low = {"title": "Intern", "location": "Pune, India", "workplace_type": "onsite",
               "salary": "INR 10,000 per month"}
        self.assertEqual(verdict(low, "workplace.allow=onsite", *floors)["filter_verdict"], "fail")
        far = {"title": "Intern", "location": "Remote (worldwide)", "workplace_type": "remote",
               "salary": "INR 10,000 per month"}
        self.assertEqual(verdict(far, *floors)["filter_verdict"], "pass")

    def test_country_floors_are_validated(self):
        with self.assertRaisesRegex(ValueError, "pay.floors_by_country"):
            config('pay.floors_by_country={"India": -1}')
        with self.assertRaisesRegex(ValueError, "pay.floors_by_country"):
            config('pay.floors_by_country=["India"]')
        with self.assertRaisesRegex(ValueError, "workplace.onsite_countries"):
            config("workplace.onsite_countries=5")
        with self.assertRaisesRegex(ValueError, "twice"):
            config('pay.floors_by_country={"US": 8000, "USA": 5000}')
        with self.assertRaisesRegex(ValueError, "not regions"):
            config('pay.floors_by_country={"Europe": 2000}')
        with self.assertRaisesRegex(ValueError, "not regions"):
            config("workplace.onsite_countries=APAC")

    def test_an_internship_stated_by_the_board_counts_without_the_word_in_the_title(self):
        job = {"title": "Software Engineer", "employment_type": "internship", "location": "Remote (worldwide)"}
        self.assertEqual(verdict(job, "role.types=internship")["filter_verdict"], "pass")
        self.assertEqual(verdict(job, "role.types=full_time")["filter_verdict"], "fail")

    def test_rescreen_uses_stored_facts(self):
        job = {"title": "Intern", "location": "Remote (worldwide)", "description": "Stipend $500 per month"}
        seen = {"k": {**job, **verdict(job)}, "old": {"title": "legacy"}}
        counts = jf.rescreen(seen, config("pay.min_amount=1000"), TODAY)
        self.assertEqual(seen["k"]["filter_verdict"], "fail")
        self.assertEqual((counts["changed"], counts["without_facts"]), (1, 1))


class WiringTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.state = self.root / "job_scraper" / "seen_jobs.json"
        self.tracker = self.root / "tracker.csv"
        self.filters = self.root / "job_filters.json"
        self.filters.write_text(json.dumps({"pay": {"min_amount": 1000}}), encoding="utf-8")

    def store(self, jobs, overrides=()):
        results = self.root / "results.json"
        results.write_text(json.dumps(jobs), encoding="utf-8")
        args = argparse.Namespace(command="store", results=results, state=self.state, tracker=self.tracker,
                                  filters=self.filters, set=list(overrides),
                                  fit_profile=self.root / "no-fit-profile.json")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(scrape_state.run(args), 0)
        return json.loads(out.getvalue())

    def entry(self, title, text):
        return {"title": title, "company": "Acme", "url": f"https://jobs.test/{title}", "location": "Remote (worldwide)",
                "description": text, "first_seen": "2026-12-15", "posted_date": None, "deadline": None,
                "fit": "high", "status": "new", "portal": "x", "source": "cli"}

    def test_store_labels_entries_drops_description_and_rank_skips_failures(self):
        out = self.store([self.entry("Rich", "Stipend $2,000 per month"), self.entry("Poor", "Stipend $200 per month")])
        self.assertEqual(out["filters"], {"pass": 1, "review": 0, "fail": 1})
        seen = json.loads(self.state.read_text(encoding="utf-8"))["seen"]
        for entry in seen.values():
            self.assertNotIn("description", entry)
            self.assertIn("filter_facts", entry)
            self.assertIn(entry["remote_label"], jf.REMOTE_LABELS)
        args = argparse.Namespace(state=self.state, tracker=self.tracker, all=False, focus=None, limit=10,
                                  include_filtered=False, today=date.today())
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rank_state.cmd_candidates(args)
        picked = json.loads(buf.getvalue())
        self.assertEqual([row["title"] for row in picked["selected"]], ["Rich"])
        self.assertEqual(picked["excluded_by_filters"], 1)
        args.include_filtered = True
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rank_state.cmd_candidates(args)
        self.assertEqual(json.loads(buf.getvalue())["eligible"], 2)

    def test_one_run_override_beats_the_file(self):
        out = self.store([self.entry("Mid", "Stipend $500 per month")], overrides=["pay.min_amount=100"])
        self.assertEqual(out["filters"]["pass"], 1)


if __name__ == "__main__":
    unittest.main()
