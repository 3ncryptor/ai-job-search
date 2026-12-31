#!/usr/bin/env python3
"""User-set job filters: each user's own values, read from job_filters.json.

The scraper used to know only what CLAUDE.md's prose deal-breakers said, and a
model had to re-read them on every run. This module turns the filters a user
cares about into data they edit once (job_filters.json, copied from
job_filters.example.json) or override for a single run (--set key=value), and
into one deterministic verdict per posting:

  pass     every active filter is met
  review   nothing failed, but a filter the user asked to hold on could not
           be checked from the posting (an "unknown" is held, never guessed)
  fail     at least one filter is definitely not met

Every posting also gets a remote label (remote_open, remote_region_locked,
hybrid_onsite or unknown), whatever the verdict.

Facts are extracted once from the posting (title, location, pay text,
description) and stored with the entry as `filter_facts`, so `rescreen` can
re-apply changed filters to stored entries without fetching anything.

Usage:
  python3 tools/job_filters.py show [--set KEY=VALUE ...]
  python3 tools/job_filters.py init
  python3 tools/job_filters.py set KEY=VALUE [KEY=VALUE ...]
  python3 tools/job_filters.py check --results jobs.json [--set KEY=VALUE ...]
  python3 tools/job_filters.py rescreen [--write] [--set KEY=VALUE ...]

Stdlib only. Nothing here fetches a page or sends anything.
"""

import argparse
import copy
import json
import os
import re
import sys
import tempfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "job_filters.json"
EXAMPLE = ROOT / "job_filters.example.json"
STATE = ROOT / "job_scraper" / "seen_jobs.json"

REMOTE_LABELS = ("remote_open", "remote_region_locked", "hybrid_onsite", "unknown")
VERDICTS = ("pass", "review", "fail")
# "open_to_me": remote roles open worldwide or to one of your countries.
# "in_my_countries": remote roles only when they name one of your countries, so
#   an India-only search leaves out roles open to everyone worldwide.
# "anywhere": no region check.
REGION_MODES = ("open_to_me", "in_my_countries", "anywhere")
ROLE_TYPES = ("internship", "freelance", "contract", "part_time", "full_time")
STAGES = ("pre_seed", "seed", "series_a", "series_b", "series_c", "growth", "public")
TIERS = ("top", "strong", "known", "weak")
# Company quality, 0-100: your tier when you gave one, else the stage the posting
# states, plus a bonus for YC backing. A rough guide for weighing a company
# against its pay, never a verdict on its own.
TIER_SCORES = {"top": 90, "strong": 75, "known": 55, "weak": 25}
STAGE_SCORES = {"pre_seed": 30, "seed": 40, "series_a": 50, "series_b": 60, "series_c": 65, "growth": 70,
                "public": 70}
YC_BONUS = 15
APPLY_METHODS = ("form", "email")
PERIODS = ("hour", "day", "week", "month", "year")
FILTER_NAMES = ("region", "workplace", "timezone", "pay", "role", "company", "skills", "posting", "apply")

# Neutral defaults: with no job_filters.json every filter is off except the
# remote check, so nobody inherits someone else's pay floor or country list.
DEFAULTS = {
    "region": {
        # One of REGION_MODES: "open_to_me" (remote roles open worldwide, or
        # limited to a region that includes one of `countries`),
        # "in_my_countries" (remote roles only when limited to one of
        # `countries`) or "anywhere" (no region check).
        "mode": "open_to_me",
        "countries": [],
        "allow_region_locked": False,
    },
    "workplace": {
        "allow": ["remote"],
        "onsite_cities": [],
        # Countries where hybrid or on-site roles are fine anywhere in the
        # country, such as ["India"]: a posting located only in "Pune" counts.
        "onsite_countries": [],
        # More cities a location may name without its country, as {"city": "country"},
        # added to the built-in table of hiring hubs (CITY_COUNTRIES).
        "city_countries": {},
    },
    "timezone": {
        "home_utc_offset": None,
        "work_hours": [9, 17],
        "min_overlap_hours": 0,
    },
    "pay": {
        "min_amount": None,
        "currency": "USD",
        "period": "month",
        "keep_unlisted": True,
        # A different floor for postings in a country, such as {"India": 30000},
        # in the same currency and period; min_amount covers every other posting.
        "floors_by_country": {},
        # Hold a job for review instead of failing it on pay when its company rates at least this
        # on company quality (0-100, see company_quality), so a strong name isn't lost to the floor
        # alone. null: the floor always decides.
        "quality_exception_at": None,
        # Value of one unit of each currency in US dollars. Approximate: edit
        # them to today's rates. Conversion between any two goes through USD.
        "rates_to_usd": {
            "USD": 1.0, "EUR": 1.08, "GBP": 1.27, "INR": 0.012, "CAD": 0.73, "AUD": 0.66,
            "SGD": 0.74, "CHF": 1.12, "JPY": 0.0067, "AED": 0.27, "NZD": 0.6, "SEK": 0.095,
        },
    },
    "role": {
        "types": [],
        "min_duration_months": None,
        "max_duration_months": None,
    },
    "company": {
        "yc_only": False,
        "stages": [],
        # Your own rating of companies you know, by name: "top", "strong", "known" or "weak".
        # It beats what the posting says about stage or YC backing (company_quality).
        "tiers": {},
    },
    "skills": {
        "keywords": [],
        "min_matches": 0,
    },
    "posting": {
        "max_age_days": None,
    },
    "apply": {
        "methods": [],
    },
    # Filters whose "can't tell from the posting" holds a job for review
    # instead of letting it through.
    "review_when_unknown": ["region"],
}


# --------------------------------------------------------------------------- config

def _deep_merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict) and key != "rates_to_usd":
            out[key] = _deep_merge(out[key], value)
        elif key == "rates_to_usd" and isinstance(value, dict) and isinstance(out.get(key), dict):
            merged = dict(out[key])
            merged.update(value)
            out[key] = merged
        else:
            out[key] = copy.deepcopy(value)
    return out


def _parse_value(raw: str, current):
    raw = raw.strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass
    if isinstance(current, list):
        return [part.strip() for part in raw.split(",") if part.strip()]
    if raw.lower() in ("none", "null", ""):
        return None
    return raw


def apply_override(config: dict, assignment: str) -> None:
    """Apply one KEY=VALUE, KEY being a dotted path into the config."""
    if "=" not in assignment:
        raise ValueError(f"override must look like key=value: {assignment!r}")
    path, raw = assignment.split("=", 1)
    parts = [p for p in path.strip().split(".") if p]
    if not parts:
        raise ValueError(f"override has no key: {assignment!r}")
    node = config
    for part in parts[:-1]:
        if not isinstance(node.get(part), dict):
            raise ValueError(f"unknown filter setting: {path}")
        node = node[part]
    leaf = parts[-1]
    if leaf not in node and not (len(parts) == 3 and parts[:2] == ["pay", "rates_to_usd"]):
        raise ValueError(f"unknown filter setting: {path}")
    node[leaf] = _parse_value(raw, node.get(leaf))


def _num_or_none(value, name, errors):
    if value is None:
        return
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        errors.append(f"{name} must be a number of 0 or more, or null")


def _list_of(value, allowed, name, errors):
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        errors.append(f"{name} must be a list of strings")
        return
    if allowed:
        bad = [v for v in value if v not in allowed]
        if bad:
            errors.append(f"{name} has unknown value(s) {bad}; allowed: {list(allowed)}")


def _no_country_codes(names, label: str, errors: list) -> None:
    """Postings name countries in words, so a two-letter code ("IN") would never match one;
    say so rather than let every remote job fail as limited to another country. US and UK,
    which postings do use, are understood."""
    for name in names if isinstance(names, list) else []:
        if isinstance(name, str) and len(name.strip().strip(".")) == 2 and canonical_country(name) == \
                re.sub(r"\s+", " ", name.strip().strip(".").lower()):
            errors.append(f"{label}: {name!r} looks like a country code; write the country's name, such as India")


def validate(config: dict) -> list[str]:
    errors: list[str] = []
    region = config.get("region", {})
    if region.get("mode") not in REGION_MODES:
        errors.append("region.mode must be one of " + ", ".join(f"'{m}'" for m in REGION_MODES))
    elif region.get("mode") == "in_my_countries" and not region.get("countries"):
        errors.append("region.mode 'in_my_countries' needs at least one country in region.countries")
    _list_of(region.get("countries"), None, "region.countries", errors)
    _no_country_codes(region.get("countries"), "region.countries", errors)
    if not isinstance(region.get("allow_region_locked"), bool):
        errors.append("region.allow_region_locked must be true or false")
    workplace = config.get("workplace", {})
    _list_of(workplace.get("allow"), ("remote", "hybrid", "onsite"), "workplace.allow", errors)
    _list_of(workplace.get("onsite_cities"), None, "workplace.onsite_cities", errors)
    _list_of(workplace.get("onsite_countries"), None, "workplace.onsite_countries", errors)
    _no_country_codes(workplace.get("onsite_countries"), "workplace.onsite_countries", errors)
    cities = workplace.get("city_countries")
    if not isinstance(cities, dict) or not all(
            isinstance(k, str) and k.strip() and isinstance(v, str) and v.strip() for k, v in cities.items()):
        errors.append('workplace.city_countries must map city names to country names, like {"Mysuru": "India"}')
    for name in workplace.get("onsite_countries") or [] if isinstance(workplace.get("onsite_countries"), list) else []:
        if isinstance(name, str) and canonical_country(name) in REGIONS:
            errors.append(f"workplace.onsite_countries takes countries, not regions like {name!r}")
    tz = config.get("timezone", {})
    offset = tz.get("home_utc_offset")
    if offset is not None and (isinstance(offset, bool) or not isinstance(offset, (int, float)) or not -12 <= offset <= 14):
        errors.append("timezone.home_utc_offset must be a number from -12 to 14, or null")
    hours = tz.get("work_hours")
    if (not isinstance(hours, list) or len(hours) != 2
            or not all(isinstance(h, (int, float)) and not isinstance(h, bool) and 0 <= h <= 24 for h in hours)
            or hours[0] >= hours[1]):
        errors.append("timezone.work_hours must be [start, end] hours, like [9, 17]")
    _num_or_none(tz.get("min_overlap_hours"), "timezone.min_overlap_hours", errors)
    pay = config.get("pay", {})
    _num_or_none(pay.get("min_amount"), "pay.min_amount", errors)
    floors = pay.get("floors_by_country")
    if not isinstance(floors, dict) or not all(
            isinstance(k, str) and k.strip() and isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0
            for k, v in floors.items()):
        errors.append('pay.floors_by_country must map country names to numbers of 0 or more, like {"India": 30000}')
    elif floors:
        seen: dict = {}
        for name in floors:
            country = canonical_country(name)
            if country in REGIONS:
                errors.append(f"pay.floors_by_country takes countries, not regions like {name!r}")
            elif country in seen:
                errors.append(f"pay.floors_by_country names {country} twice ({seen[country]!r} and {name!r})")
            seen[country] = name
    rates = pay.get("rates_to_usd")
    if not isinstance(rates, dict) or not all(
            isinstance(k, str) and isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0
            for k, v in rates.items()):
        errors.append("pay.rates_to_usd must map currency codes to positive numbers")
        rates = {}
    if not isinstance(pay.get("currency"), str) or pay.get("currency", "").upper() not in {k.upper() for k in rates}:
        errors.append("pay.currency must be a currency code listed in pay.rates_to_usd")
    if pay.get("period") not in PERIODS:
        errors.append(f"pay.period must be one of {list(PERIODS)}")
    if not isinstance(pay.get("keep_unlisted"), bool):
        errors.append("pay.keep_unlisted must be true or false")
    role = config.get("role", {})
    _list_of(role.get("types"), ROLE_TYPES, "role.types", errors)
    _num_or_none(role.get("min_duration_months"), "role.min_duration_months", errors)
    _num_or_none(role.get("max_duration_months"), "role.max_duration_months", errors)
    company = config.get("company", {})
    if not isinstance(company.get("yc_only"), bool):
        errors.append("company.yc_only must be true or false")
    _list_of(company.get("stages"), STAGES, "company.stages", errors)
    tiers = company.get("tiers")
    if not isinstance(tiers, dict) or not all(isinstance(k, str) and k.strip() and v in TIERS
                                              for k, v in tiers.items()):
        errors.append(f'company.tiers must map company names to one of {list(TIERS)}, like {{"Google": "top"}}')
    exception = pay.get("quality_exception_at")
    if exception is not None and (isinstance(exception, bool) or not isinstance(exception, (int, float))
                                  or not 0 <= exception <= 100):
        errors.append("pay.quality_exception_at must be a number from 0 to 100, or null")
    skills = config.get("skills", {})
    _list_of(skills.get("keywords"), None, "skills.keywords", errors)
    _num_or_none(skills.get("min_matches"), "skills.min_matches", errors)
    _num_or_none(config.get("posting", {}).get("max_age_days"), "posting.max_age_days", errors)
    _list_of(config.get("apply", {}).get("methods"), APPLY_METHODS, "apply.methods", errors)
    _list_of(config.get("review_when_unknown"), FILTER_NAMES, "review_when_unknown", errors)
    unknown_top = sorted(set(config) - set(DEFAULTS) - {"_comment"})
    if unknown_top:
        errors.append(f"unknown top-level setting(s): {unknown_top}")
    return errors


def load_config(path: Path | None = None, overrides=None) -> dict:
    """Defaults, then the user's file, then one-run overrides. Raises ValueError."""
    path = path or CONFIG
    config = copy.deepcopy(DEFAULTS)
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path.name} is not valid JSON: {exc}") from exc
        if not isinstance(data, dict):
            raise ValueError(f"{path.name} must hold a JSON object")
        config = _deep_merge(config, data)
    for assignment in overrides or []:
        apply_override(config, assignment)
    errors = validate(config)
    if errors:
        raise ValueError("; ".join(errors))
    return config


def save_config(path: Path, config: dict) -> None:
    errors = validate(config)
    if errors:
        raise ValueError("; ".join(errors))
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".job_filters.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(config, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


# --------------------------------------------------------------------------- fact extraction

COUNTRY_ALIASES = {
    "us": "united states", "usa": "united states", "u.s.": "united states", "united states of america": "united states",
    "america": "united states", "uk": "united kingdom", "u.k.": "united kingdom", "britain": "united kingdom",
    "great britain": "united kingdom", "england": "united kingdom", "uae": "united arab emirates",
    "deutschland": "germany", "bharat": "india",
}
# Region words a posting uses, and the countries each covers (a short list:
# a region that is not here is compared by name only).
REGIONS = {
    "europe": {"germany", "france", "spain", "italy", "netherlands", "poland", "portugal", "sweden", "denmark",
               "norway", "finland", "ireland", "belgium", "austria", "switzerland", "czech republic", "romania",
               "greece", "hungary", "united kingdom", "estonia", "latvia", "lithuania", "croatia", "bulgaria"},
    "eu": {"germany", "france", "spain", "italy", "netherlands", "poland", "portugal", "sweden", "denmark",
           "finland", "ireland", "belgium", "austria", "czech republic", "romania", "greece", "hungary",
           "estonia", "latvia", "lithuania", "croatia", "bulgaria"},
    "emea": {"germany", "france", "spain", "italy", "netherlands", "poland", "portugal", "united kingdom",
             "ireland", "united arab emirates", "israel", "south africa", "egypt", "nigeria", "kenya", "sweden"},
    "apac": {"india", "singapore", "australia", "japan", "indonesia", "philippines", "vietnam", "malaysia",
             "new zealand", "south korea", "thailand", "hong kong", "sri lanka", "bangladesh", "pakistan"},
    "asia": {"india", "singapore", "japan", "indonesia", "philippines", "vietnam", "malaysia", "south korea",
             "thailand", "hong kong", "sri lanka", "bangladesh", "pakistan", "china"},
    "north america": {"united states", "canada", "mexico"},
    "americas": {"united states", "canada", "mexico", "brazil", "argentina", "colombia", "chile", "peru"},
    "latam": {"mexico", "brazil", "argentina", "colombia", "chile", "peru", "uruguay", "costa rica"},
    "south asia": {"india", "sri lanka", "bangladesh", "pakistan", "nepal"},
}
KNOWN_COUNTRIES = set().union(*REGIONS.values()) | set(COUNTRY_ALIASES.values()) | {
    "canada", "brazil", "china", "israel", "turkey", "ukraine", "nepal", "russia"}
# Cities a posting often gives without its country. A short list of the
# commonest hiring hubs; any other city needs its country in the location.
CITY_COUNTRIES = {
    "bengaluru": "india", "bangalore": "india", "mumbai": "india", "new delhi": "india", "delhi": "india",
    "gurugram": "india", "gurgaon": "india", "noida": "india", "hyderabad": "india", "pune": "india",
    "chennai": "india", "kolkata": "india", "ahmedabad": "india", "jaipur": "india", "kochi": "india",
    "indore": "india", "chandigarh": "india",
}

WORLDWIDE = re.compile(r"\b(worldwide|world-wide|anywhere|global(?:ly)?|any\s+location|any\s+country|location[- ]independent|fully\s+distributed)\b", re.I)
REMOTE = re.compile(r"\b(remote|work\s+from\s+home|wfh|distributed\s+team|telecommute)\b", re.I)
HYBRID = re.compile(r"\bhybrid\b", re.I)
ONSITE = re.compile(r"\b(on[- ]?site|in[- ]office|in[- ]person|office[- ]based)\b", re.I)
NOT_REMOTE = re.compile(r"\b(not\s+(?:a\s+)?remote|no\s+remote|non[- ]remote)\b", re.I)
RESTRICT = re.compile(
    r"remote\s*[\(\[,\-–:]?\s*(?:only\s+)?(?:in\s+|within\s+|from\s+)?([a-z.\s]{2,40}?)\s*(?:only|based)?\s*[\)\]]"
    r"|remote\s*[\-–:,]\s*([a-z.\s]{2,30})\b"
    r"|(?:must\s+(?:be\s+)?(?:based|located|reside|live)\s+in|candidates?\s+(?:based\s+)?in|open\s+to\s+candidates\s+in)\s+(?:the\s+)?([a-z.\s]{2,40})",
    re.I)

CURRENCY_SYMBOLS = {"$": "USD", "us$": "USD", "€": "EUR", "£": "GBP", "₹": "INR", "rs": "INR", "rs.": "INR",
                    "inr": "INR", "c$": "CAD", "a$": "AUD", "s$": "SGD", "¥": "JPY", "chf": "CHF", "aed": "AED",
                    "usd": "USD", "eur": "EUR", "gbp": "GBP", "cad": "CAD", "aud": "AUD", "sgd": "SGD",
                    "jpy": "JPY", "nzd": "NZD", "sek": "SEK"}
_CUR = r"(?P<cur>us\$|c\$|a\$|s\$|[$€£₹¥]|\b(?:rs\.?|inr|usd|eur|gbp|cad|aud|sgd|chf|jpy|aed|nzd|sek)\b)"
_NUM = r"(?P<{n}>\d{{1,3}}(?:[,\s]\d{{2,3}})+|\d+(?:\.\d+)?)\s*(?P<{n}m>k|lpa|lakhs?|lacs?|l|cr|m)?\b"
PAY = re.compile(
    _CUR + r"\s*" + _NUM.format(n="a") + r"(?:\s*(?:-|–|to)\s*(?:" + _CUR.replace("cur", "cur2") + r"\s*)?" + _NUM.format(n="b") + r")?"
    r"(?P<tail>[^\n.;]{0,24})",
    re.I)
PERIOD_WORDS = (
    ("hour", r"(?:/|per\s+|an?\s+)(?:hr|hour)\b|hourly"),
    ("day", r"(?:/|per\s+|a\s+)day\b|daily|day\s+rate"),
    ("week", r"(?:/|per\s+|a\s+)(?:wk|week)\b|weekly"),
    ("month", r"(?:/|per\s+|a\s+)(?:mo|month)\b|monthly|\bpm\b|p\.m\.|stipend"),
    ("year", r"(?:/|per\s+|a\s+)(?:yr|year|annum)\b|annual(?:ly)?|\bpa\b|p\.a\.|lpa|ctc"),
)
PAY_CONTEXT = re.compile(r"salary|stipend|compensation|\bpay\b|ctc|rate|per\s+(?:hour|day|week|month|year|annum)|/\s*(?:hr|hour|day|wk|week|mo|month|yr|year)|hourly|monthly|annual|lpa", re.I)
# "2,000 EUR a month", "6 LPA": the amount before the currency (or no currency
# at all where LPA names it).
PAY_AFTER = re.compile(
    r"(?<![\w.])(?P<a>\d{1,3}(?:[,\s]\d{2,3})+|\d+(?:\.\d+)?)\s*(?P<am>k|l|lakhs?|lacs?|cr)?"
    r"(?:\s*(?:-|–|to)\s*(?P<b>\d{1,3}(?:[,\s]\d{2,3})+|\d+(?:\.\d+)?)\s*(?P<bm>k|l|lakhs?|lacs?|cr)?)?"
    r"\s*(?P<cur>\b(?:inr|usd|eur|gbp|cad|aud|sgd|chf|jpy|aed|nzd|sek|lpa)\b|rupees|dollars|euros)"
    r"(?P<tail>[^\n.;]{0,24})",
    re.I)
WORD_CURRENCY = {"lpa": "INR", "rupees": "INR", "dollars": "USD", "euros": "EUR"}
TZ_ABBR = {"utc": 0, "gmt": 0, "bst": 1, "cet": 1, "cest": 2, "eet": 2, "ist": 5.5, "sgt": 8, "jst": 9,
           "aest": 10, "est": -5, "edt": -4, "cst": -6, "cdt": -5, "mst": -7, "pst": -8, "pdt": -7,
           "wib": 7, "pkt": 5}
TZ_NAMED = {"eastern": -5, "central": -6, "mountain": -7, "pacific": -8, "us hours": -5, "european hours": 1,
            "uk hours": 0, "india hours": 5.5}
TZ_OFFSET = re.compile(r"\b(?:utc|gmt)\s*([+\-−]\s*\d{1,2}(?::?(?:30|45))?)\b", re.I)
TZ_NAMED_RE = re.compile(r"\b(" + "|".join(TZ_NAMED) + r")(?:\s+time(?:\s*zone)?|\s+hours)?\b", re.I)
DURATION = re.compile(r"\b(\d{1,2})(?:\s*(?:-|–|to)\s*(\d{1,2}))?[\s-]*(month|week)s?\b", re.I)
EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
EMAIL_APPLY = re.compile(r"(?:email|e-mail|send|mail)\s+(?:us\s+)?(?:your\s+)?(?:cv|resume|résumé|application|portfolio)|apply\s+(?:by|via)\s+e-?mail", re.I)
ATS_HOSTS = ("greenhouse.io", "lever.co", "ashbyhq.com", "workable.com", "smartrecruiters.com", "bamboohr.com",
             "recruitee.com", "teamtailor.com", "personio", "workday", "breezy.hr", "jobvite.com", "wellfound.com",
             "workatastartup.com", "internshala.com", "linkedin.com")
YC = re.compile(r"\b(y\s?combinator|yc[- ]backed|backed\s+by\s+yc|yc\s+(?:[wsf]\d{2}|company|startup)|\(yc\s+[wsf]\d{2}\)|[wsf]\d{2}\s+batch)\b", re.I)
STAGE_PATTERNS = (
    ("pre_seed", r"pre[- ]seed"), ("seed", r"(?<!pre[- ])\bseed(?:[- ]stage|[- ]funded| round)?\b"),
    ("series_a", r"series\s+a\b"), ("series_b", r"series\s+b\b"), ("series_c", r"series\s+[c-f]\b"),
    ("public", r"publicly\s+(?:traded|listed)|\b(?:nasdaq|nyse)\b"), ("growth", r"growth[- ]stage"),
)
TOKEN = re.compile(r"[a-z0-9][a-z0-9+#.]{0,29}")
MAX_TERMS = 400


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def canonical_country(name: str) -> str:
    name = re.sub(r"\s+", " ", name.strip().strip(".").lower())
    return COUNTRY_ALIASES.get(name, name)


def _place_set(phrase: str) -> tuple[set, bool]:
    """Countries a restriction phrase names, and whether it named anything we know."""
    phrase = phrase.lower()
    found: set[str] = set()
    for region, countries in REGIONS.items():
        if re.search(r"\b" + re.escape(region) + r"\b", phrase):
            found |= countries
            found.add(region)
    for alias, country in COUNTRY_ALIASES.items():
        if re.search(r"(?<![a-z.])" + re.escape(alias) + r"(?![a-z])", phrase):
            found.add(country)
    for country in KNOWN_COUNTRIES:
        if re.search(r"\b" + re.escape(country) + r"\b", phrase):
            found.add(country)
    return found, bool(found)


def location_countries(location, extra_cities: dict | None = None) -> set:
    """Countries a posting's location names, part by part ("Chennai or Singapore").

    Region words ("APAC", "Europe") are not expanded here: a hybrid role in
    "Singapore (APAC)" is in Singapore, not in every APAC country. A known
    city counts for its country only in a part that names no country, so
    "Hyderabad, Sindh, Pakistan" is not India. Short aliases ("US", "UK") count
    only in capitals: "Join us in Pune" is not the United States.
    `extra_cities` is the user's workplace.city_countries, added to CITY_COUNTRIES.
    """
    cities = dict(CITY_COUNTRIES)
    cities.update({_text(k).lower(): canonical_country(v) for k, v in (extra_cities or {}).items() if _text(k)})
    if not isinstance(location, str) or not location.strip():
        return set()
    found = set()
    for part in re.split(r"\s+(?:or|and)\s+|[/;|&]", location):
        lowered = part.lower()
        named = set()
        for alias, country in COUNTRY_ALIASES.items():
            short = len(alias.replace(".", "")) <= 3
            haystack, needle = (part, alias.upper()) if short else (lowered, alias)
            if re.search(r"(?<![A-Za-z.])" + re.escape(needle) + r"(?![A-Za-z])", haystack):
                named.add(country)
        named |= {country for country in KNOWN_COUNTRIES if re.search(r"\b" + re.escape(country) + r"\b", lowered)}
        if not named:
            named = {country for city, country in cities.items()
                     if re.search(r"\b" + re.escape(city) + r"\b", lowered)}
        found |= named
    return found


def _workplace(job: dict, text: str) -> tuple[str | None, list]:
    """('remote'|'hybrid'|'onsite'|None, restriction list or ['worldwide'] or [])."""
    field = " ".join(_text(job.get(k)) for k in ("workplace_type", "workplace", "remote")).lower()
    location = _text(job.get("location"))
    head = f"{_text(job.get('title'))} {location} {field}"
    kind = None
    if field:
        if "hybrid" in field:
            kind = "hybrid"
        elif "remote" in field or field in ("true", "yes"):
            kind = "remote"
        elif "onsite" in field or "on-site" in field or "office" in field:
            kind = "onsite"
    if kind is None:
        for source in (head, text):
            if NOT_REMOTE.search(source):
                kind = "onsite"
            elif HYBRID.search(source):
                kind = "hybrid"
            elif REMOTE.search(source):
                kind = "remote"
            elif ONSITE.search(source):
                kind = "onsite"
            if kind:
                break
    if kind is None and WORLDWIDE.search(head):
        kind = "remote"  # "Anywhere" / "Worldwide" as a location means remote
    scope: list = []
    if kind == "remote":
        for source in (location, head, text):
            if not source:
                continue
            if WORLDWIDE.search(source):
                scope = ["worldwide"]
                break
            places = set()
            for match in RESTRICT.finditer(source):
                phrase = next((g for g in match.groups() if g), "")
                names, known = _place_set(phrase)
                if known:
                    places |= names
            if not places and source is location:
                names, known = _place_set(location)
                if known:
                    places = names
            if places:
                scope = sorted(places, key=lambda p: (p not in REGIONS, p))  # region names first
                break
    return kind, scope


def _amount(number: str, mult: str | None) -> float:
    number = number.replace(",", "").replace(" ", "")
    value = float(number)
    mult = (mult or "").lower()
    if mult == "k":
        value *= 1_000
    elif mult in ("l", "lpa", "lakh", "lakhs", "lac", "lacs"):
        value *= 100_000
    elif mult == "cr":
        value *= 10_000_000
    elif mult == "m":
        value *= 1_000_000
    return value


def _pay(job: dict, text: str) -> dict | None:
    explicit = " ".join(_text(job.get(k)) for k in ("salary", "pay", "compensation", "stipend"))
    for source, needs_context in ((explicit, False), (text, True)):
        matches = sorted(list(PAY.finditer(source)) + list(PAY_AFTER.finditer(source)), key=lambda m: m.start())
        for match in matches:
            window = source[max(0, match.start() - 40): match.end() + 10]
            if needs_context and not PAY_CONTEXT.search(window):
                continue
            code = match.group("cur").lower().strip()
            cur = CURRENCY_SYMBOLS.get(code) or WORD_CURRENCY.get(code)
            if not cur:
                continue
            low = _amount(match.group("a"), match.group("am"))
            high = _amount(match.group("b"), match.group("bm")) if match.group("b") else low
            if match.group("b") and not match.group("am") and match.group("bm"):
                low = _amount(match.group("a"), match.group("bm"))  # "$60-80k"
            mult = (match.group("bm") or match.group("am") or "").lower()
            period = None
            # A period said after the amount ("a year") decides before a word in front of it
            # ("Stipend"), so "Stipend INR 600,000 a year" stays yearly.
            scopes = (match.group("tail") or "", window[-30:])
            if mult == "lpa" or code == "lpa":
                period = "year"
                if code == "lpa" and not mult and high < 1_000:  # "6 LPA" is six lakh a year
                    low, high = low * 100_000, high * 100_000
            else:
                # LPA already says per year, so a word after it ("stipend to be confirmed") can't change that.
                period = next((name for scope in scopes for name, pattern in PERIOD_WORDS
                               if re.search(pattern, scope, re.I)), None)
            if period is None:
                if needs_context:
                    continue
                # An explicit pay field with no period: a large figure is yearly.
                period = "year" if high >= 20_000 and cur not in ("INR", "JPY") else None
                if period is None:
                    continue
            if high < low:
                low, high = high, low
            if high <= 0:
                continue
            return {"min": low, "max": high, "currency": cur, "period": period}
    return None


def _offsets(text: str) -> list:
    found = set()
    for match in TZ_OFFSET.finditer(text):
        raw = match.group(1).replace("−", "-").replace(" ", "")
        sign = -1 if raw.startswith("-") else 1
        body = raw[1:]
        if ":" in body:
            h, m = body.split(":")
        elif len(body) > 2:
            h, m = body[:-2], body[-2:]
        else:
            h, m = body, "0"
        found.add(sign * (int(h) + int(m) / 60))
    # Upper case only, and no two-letter forms: "PT" and "MT" mean other
    # things in postings far more often than Pacific or Mountain time.
    for match in re.finditer(r"\b(UTC|GMT|BST|CEST|CET|EET|IST|SGT|JST|AEST|EST|EDT|CST|CDT|MST|PST|PDT|WIB|PKT)\b(?!\s*[+\-−]\s*\d)", text):
        found.add(TZ_ABBR[match.group(1).lower()])
    for match in TZ_NAMED_RE.finditer(text):
        word = match.group(1).lower()
        trailing = text[match.end(1): match.end(1) + 14].lower()
        if word in ("eastern", "central", "mountain", "pacific") and not re.match(r"\s+(time|standard|hours|tz)", trailing):
            continue
        found.add(TZ_NAMED[word])
    return sorted(found)


def _role_type(job: dict, text: str) -> str | None:
    title = _text(job.get("title")).lower()
    if re.search(r"\bintern(ship)?s?\b|\btrainee\b", title):
        return "internship"
    etype = job.get("employment_type")
    if etype in ROLE_TYPES:  # a portal or board that states the type, internship included
        return etype
    if re.search(r"\binternship\b", text, re.I):
        return "internship"
    for name, pattern in (("freelance", r"\bfreelance\b"), ("contract", r"\bcontract(?:or)?\b"),
                          ("part_time", r"\bpart[- ]time\b"), ("full_time", r"\bfull[- ]time\b")):
        if re.search(pattern, f"{title} {text}", re.I):
            return name
    return None


def _duration(text: str) -> float | None:
    for match in DURATION.finditer(text):
        window = text[max(0, match.start() - 50): match.end() + 30].lower()
        if not re.search(r"internship|duration|contract|engagement|program|period|long|for\s+\d", window):
            continue
        n = float(match.group(2) or match.group(1))
        return n if match.group(3).lower().startswith("month") else round(n / 4.33, 1)
    return None


def _apply_method(job: dict, text: str) -> str | None:
    if job.get("apply_email") or EMAIL_APPLY.search(text) and EMAIL.search(text):
        return "email"
    url = _text(job.get("apply_url") or job.get("url")).lower()
    if any(host in url for host in ATS_HOSTS) or re.search(r"apply\s+(?:now|here|online|on\s+our)", text, re.I):
        return "form"
    return None


def extract_facts(job: dict) -> dict:
    """Config-independent facts from a posting, safe to store with the entry."""
    text = " ".join(_text(job.get(k)) for k in ("description", "summary", "snippet"))
    full = f"{_text(job.get('title'))} {_text(job.get('location'))} {text}"
    kind, scope = _workplace(job, text)
    stage = None
    if isinstance(job.get("company_stage"), str) and job["company_stage"] in STAGES:
        stage = job["company_stage"]
    else:
        for name, pattern in STAGE_PATTERNS:
            if re.search(pattern, full, re.I):
                stage = name
                break
    yc = bool(job.get("yc_batch")) or bool(YC.search(full)) or None
    terms = []
    seen = set()
    for token in TOKEN.findall(full.lower()):
        token = token.rstrip(".")
        if token and token not in seen:
            seen.add(token)
            terms.append(token)
            if len(terms) >= MAX_TERMS:
                break
    posted = job.get("posted_date")
    return {
        "workplace": kind,
        "remote_scope": scope,
        "location": _text(job.get("location")) or None,
        "company": _text(job.get("company")) or None,
        "pay": _pay(job, text),
        "utc_offsets": _offsets(full),
        "role_type": _role_type(job, text),
        "duration_months": _duration(full),
        "yc": yc,
        "stage": stage,
        "apply_method": _apply_method(job, text),
        "posted_date": posted if isinstance(posted, str) else None,
        "terms": terms,
    }


# --------------------------------------------------------------------------- evaluation

def remote_label(facts: dict, config: dict) -> str:
    kind = facts.get("workplace")
    if kind in ("hybrid", "onsite"):
        return "hybrid_onsite"
    if kind != "remote":
        return "unknown"
    scope = facts.get("remote_scope") or []
    if config["region"]["mode"] == "anywhere" or "worldwide" in scope:
        return "remote_open"
    if not scope:
        # "Remote" alone often means remote within the employer's own
        # country, so where it hires is unknown, not assumed worldwide.
        return "unknown"
    mine = {canonical_country(c) for c in config["region"]["countries"]}
    if mine & set(scope):
        return "remote_open"
    return "remote_region_locked"


def _convert(amount: float, cur: str, to: str, rates: dict) -> float | None:
    upper = {k.upper(): v for k, v in rates.items()}
    if cur.upper() not in upper or to.upper() not in upper:
        return None
    return amount * upper[cur.upper()] / upper[to.upper()]


# A month is exactly a twelfth of a working year, so 480,000 a year is 40,000 a month, not 39,999.
PERIOD_IN_HOURS = {"hour": 1, "day": 8, "week": 40, "month": 2080 / 12, "year": 2080}


def _to_period(amount: float, src: str, dst: str) -> float:
    return amount / PERIOD_IN_HOURS[src] * PERIOD_IN_HOURS[dst]


def pay_in_my_terms(pay, config: dict) -> dict | None:
    """A posting's pay facts in your filter's currency and period, or None when there is
    no amount, no period, or no rate for its currency. Approximate: it uses your rates."""
    if not isinstance(pay, dict) or pay.get("period") not in PERIODS:
        return None
    cfg = config["pay"]
    out = {"currency": cfg["currency"], "period": cfg["period"]}
    for end in ("min", "max"):
        amount = pay.get(end)
        if isinstance(amount, bool) or not isinstance(amount, (int, float)):
            out[end] = None
            continue
        value = _convert(amount, pay.get("currency") or "", cfg["currency"], cfg["rates_to_usd"])
        if value is None:
            return None
        out[end] = round(_to_period(value, pay["period"], cfg["period"]))
    if out["min"] is None and out["max"] is None:
        return None
    return out


def _overlap(job_offset: float, config: dict) -> float:
    home = config["timezone"]["home_utc_offset"]
    start, end = config["timezone"]["work_hours"]
    # Both sides work the same local hours; shift the job's window into home time.
    shift = home - job_offset
    js, je = start + shift, end + shift
    best = 0.0
    for k in (-24, 0, 24):
        best = max(best, min(end, je + k) - max(start, js + k))
    return max(0.0, best)


def _company_key(name) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", str(name or "").lower()).split())


def company_quality(facts: dict, config: dict) -> tuple[int | None, str]:
    """(0-100 or None when nothing is known, why) for the posting's company."""
    tiers = {_company_key(k): v for k, v in config["company"].get("tiers", {}).items()}
    name = facts.get("company")
    tier = tiers.get(_company_key(name)) if name else None
    if tier:
        return TIER_SCORES[tier], f"you rate {name} {tier}"
    stage, yc = facts.get("stage"), facts.get("yc")
    if stage in STAGE_SCORES:
        score = min(100, STAGE_SCORES[stage] + (YC_BONUS if yc else 0))
        return score, stage.replace("_", " ") + (", YC-backed" if yc else "")
    if yc:
        return STAGE_SCORES["seed"] + YC_BONUS, "YC-backed"
    return None, "nothing known about the company"


def evaluate(facts: dict, config: dict, today: date | None = None) -> dict:
    """Verdict, remote label and one reason per active filter."""
    today = today or date.today()
    checks = []  # (filter, "pass"|"fail"|"unknown", reason)

    label = remote_label(facts, config)
    kind = facts.get("workplace")
    allow = set(config["workplace"]["allow"])
    cities = [c.lower() for c in config["workplace"]["onsite_cities"]]
    onsite_countries = {canonical_country(c) for c in config["workplace"]["onsite_countries"]}
    location = (facts.get("location") or "").lower()
    countries = location_countries(facts.get("location"), config["workplace"]["city_countries"])
    if kind is None:
        checks.append(("workplace", "unknown", "the posting doesn't say remote, hybrid or on-site"))
    elif kind in allow or (kind in ("hybrid", "onsite") and (any(c and c in location for c in cities)
                                                             or countries & onsite_countries)):
        checks.append(("workplace", "pass", f"{kind} is allowed"))
    else:
        checks.append(("workplace", "fail", f"{kind}, and your filters allow {', '.join(sorted(allow)) or 'nothing'}"))

    if kind == "remote" and config["region"]["mode"] != "anywhere":
        if label == "unknown":
            checks.append(("region", "unknown", "remote, but the posting doesn't say where it hires"))
        elif label == "remote_open":
            scope = facts.get("remote_scope") or []
            mine = {canonical_country(c) for c in config["region"]["countries"]}
            if config["region"]["mode"] == "in_my_countries" and not mine & set(scope):
                checks.append(("region", "fail", "remote and open worldwide, and you've chosen roles in your countries only"))
            else:
                where = "open worldwide" if "worldwide" in scope else "open to your countries"
                checks.append(("region", "pass", where))
        elif config["region"]["allow_region_locked"]:
            checks.append(("region", "pass", "remote but limited to " + ", ".join(facts.get("remote_scope")[:4]) + " (you allow region-locked roles)"))
        else:
            checks.append(("region", "fail", "remote but limited to " + ", ".join(facts.get("remote_scope")[:4])))
    elif kind is None and config["region"]["mode"] != "anywhere":
        checks.append(("region", "unknown", "the posting doesn't say where it hires"))

    tz = config["timezone"]
    if tz["home_utc_offset"] is not None and (tz["min_overlap_hours"] or 0) > 0:
        offsets = facts.get("utc_offsets") or []
        if not offsets:
            checks.append(("timezone", "unknown", "no time zone stated"))
        else:
            best = max(_overlap(o, config) for o in offsets)
            ok = best >= tz["min_overlap_hours"]
            checks.append(("timezone", "pass" if ok else "fail", f"{best:g}h overlap with your working hours"))

    pay_cfg = config["pay"]
    floor, floor_place = pay_cfg["min_amount"], None
    scope = set(facts.get("remote_scope") or [])
    # A remote limit by region ("APAC") covers many countries; only a limit
    # that names countries puts the posting in one of them.
    places = countries | (scope if not scope & set(REGIONS) else set())
    country_floors = {canonical_country(k): (k, v) for k, v in pay_cfg["floors_by_country"].items()}
    matched = [country_floors[c] for c in sorted(places) if c in country_floors]
    if matched:
        # A posting that names several of your countries gets the lowest of their floors.
        floor_place, floor = min(matched, key=lambda kv: kv[1])
    if floor:
        pay = facts.get("pay")
        amount = None
        if isinstance(pay, dict):
            amount = pay.get("max") if isinstance(pay.get("max"), (int, float)) else pay.get("min")
        if not isinstance(amount, (int, float)) or isinstance(amount, bool):
            # keep_unlisted false: no listed pay fails, or is held for review
            # when "pay" is in review_when_unknown.
            if pay_cfg["keep_unlisted"]:
                result = "pass"
            else:
                result = "unknown" if "pay" in config["review_when_unknown"] else "fail"
            checks.append(("pay", result, "no pay listed"))
        elif pay.get("period") not in PERIODS:
            checks.append(("pay", "unknown", "pay listed without a period"))
        else:
            top = _convert(amount, pay.get("currency") or "", pay_cfg["currency"], pay_cfg["rates_to_usd"])
            if top is None:
                checks.append(("pay", "unknown", f"pay in {pay['currency']}, which has no rate in your filters"))
            else:
                top = _to_period(top, pay["period"], pay_cfg["period"])
                ok = top >= floor
                where = f" for {floor_place}" if floor_place else ""
                reason = (f"up to about {round(top):,} {pay_cfg['currency']} a {pay_cfg['period']}"
                          f" (your floor{where} is {floor:,})")
                quality, why = company_quality(facts, config)
                exception = pay_cfg.get("quality_exception_at")
                if not ok and exception is not None and quality is not None and quality >= exception:
                    # Held, never passed: a strong company below your floor is yours to weigh.
                    checks.append(("pay", "hold", f"{reason}, but company quality is {quality} ({why})"))
                else:
                    checks.append(("pay", "pass" if ok else "fail", reason))

    role = config["role"]
    if role["types"]:
        rtype = facts.get("role_type")
        if rtype is None:
            checks.append(("role", "unknown", "role type not stated"))
        else:
            ok = rtype in role["types"]
            checks.append(("role", "pass" if ok else "fail", rtype.replace("_", "-")))
    if role["min_duration_months"] or role["max_duration_months"]:
        months = facts.get("duration_months")
        if months is None:
            checks.append(("role", "unknown", "duration not stated"))
        else:
            ok = (not role["min_duration_months"] or months >= role["min_duration_months"]) and (
                not role["max_duration_months"] or months <= role["max_duration_months"])
            checks.append(("role", "pass" if ok else "fail", f"{months:g} months"))

    company = config["company"]
    if company["yc_only"] or company["stages"]:
        yc, stage = facts.get("yc"), facts.get("stage")
        ok = (company["yc_only"] and yc) or (company["stages"] and stage in company["stages"])
        if ok:
            checks.append(("company", "pass", "YC-backed" if yc and company["yc_only"] else stage.replace("_", " ")))
        elif yc is None and stage is None:
            checks.append(("company", "unknown", "company stage not stated"))
        else:
            checks.append(("company", "fail", stage.replace("_", " ") if stage else "not YC-backed"))

    skills = config["skills"]
    if skills["keywords"] and skills["min_matches"]:
        terms = set(facts.get("terms") or [])
        hits = [k for k in skills["keywords"] if all(w in terms for w in k.lower().split())]
        ok = len(hits) >= skills["min_matches"]
        checks.append(("skills", "pass" if ok else "fail",
                       f"{len(hits)} of your skills mentioned" + (f": {', '.join(hits[:5])}" if hits else "")))

    max_age = config["posting"]["max_age_days"]
    if max_age:
        try:
            posted = date.fromisoformat(facts.get("posted_date") or "")
        except ValueError:
            posted = None
        if posted is None:
            checks.append(("posting", "unknown", "no posting date"))
        else:
            age = (today - posted).days
            checks.append(("posting", "pass" if age <= max_age else "fail", f"posted {age} days ago"))

    methods = config["apply"]["methods"]
    if methods:
        method = facts.get("apply_method")
        if method is None:
            checks.append(("apply", "unknown", "how to apply isn't clear"))
        else:
            checks.append(("apply", "pass" if method in methods else "fail", f"apply by {method}"))

    hold = set(config["review_when_unknown"])
    if any(result == "fail" for _, result, _ in checks):
        verdict = "fail"
    elif any((result == "unknown" and name in hold) or result == "hold" for name, result, _ in checks):
        verdict = "review"
    else:
        verdict = "pass"
    reasons = [f"{name}: {reason}" for name, result, reason in checks
               if result in ("fail", "hold") or (result == "unknown" and (verdict != "pass" or name in hold))]
    if verdict == "pass":
        reasons = [f"{name}: {reason}" for name, result, reason in checks if result == "pass"][:4]
    return {"filter_verdict": verdict, "remote_label": label, "filter_reasons": reasons}


def screen(job: dict, config: dict, today: date | None = None) -> dict:
    """Facts plus verdict for a freshly fetched posting (the fields stored on the entry)."""
    facts = extract_facts(job)
    return {"filter_facts": facts, **evaluate(facts, config, today)}


# --------------------------------------------------------------------------- CLI

def _force_utf8_output() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            reconfigure(encoding="utf-8")


def _load_jobs(path: Path) -> list:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read {path}: {exc}") from exc
    if isinstance(data, dict):
        data = data.get("results")
    if not isinstance(data, list):
        raise ValueError("results must be a JSON array of jobs")
    return data


def rescreen(seen: dict, config: dict, today: date | None = None) -> dict:
    """Re-apply filters to stored entries that carry facts. Mutates `seen`."""
    counts = {verdict: 0 for verdict in VERDICTS}
    counts["changed"] = 0  # a verdict that moved
    counts["updated"] = 0  # any stored result that moved, a reason's wording included
    counts["without_facts"] = 0
    for entry in seen.values():
        if not isinstance(entry, dict):
            continue
        facts = entry.get("filter_facts")
        if not isinstance(facts, dict):
            counts["without_facts"] += 1
            continue
        if "company" not in facts:  # stored before facts carried the company
            facts = {**facts, "company": entry.get("company") if isinstance(entry.get("company"), str) else None}
        result = evaluate(facts, config, today)
        if entry.get("filter_verdict") != result["filter_verdict"]:
            counts["changed"] += 1
        if any(entry.get(k) != v for k, v in result.items()):
            counts["updated"] += 1
        entry.update(result)
        counts[result["filter_verdict"]] += 1
    return counts


def main(argv=None) -> int:
    _force_utf8_output()
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", type=Path, default=CONFIG, help="filters file (default job_filters.json)")
    common.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                        help="override one setting for this run, e.g. pay.min_amount=50000")
    common.add_argument("--today", type=date.fromisoformat, default=None)
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("show", parents=[common], help="print the filters in effect")
    sub.add_parser("init", parents=[common], help="create job_filters.json from the example")
    setp = sub.add_parser("set", parents=[common], help="save settings to job_filters.json")
    setp.add_argument("assignments", nargs="+", metavar="KEY=VALUE")
    check = sub.add_parser("check", parents=[common], help="screen a JSON array of postings")
    check.add_argument("--results", type=Path, required=True)
    resc = sub.add_parser("rescreen", parents=[common], help="re-apply filters to stored jobs")
    resc.add_argument("--state", type=Path, default=STATE)
    resc.add_argument("--write", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            if args.config.exists():
                print(json.dumps({"created": False, "path": args.config.name, "note": "already exists"}))
                return 0
            example = json.loads(EXAMPLE.read_text(encoding="utf-8")) if EXAMPLE.is_file() else DEFAULTS
            save_config(args.config, _deep_merge(DEFAULTS, example))
            print(json.dumps({"created": True, "path": args.config.name}))
            return 0
        if args.command == "set":
            config = load_config(args.config)
            for assignment in args.assignments:
                apply_override(config, assignment)
            save_config(args.config, config)
            print(json.dumps({"saved": args.config.name, "changed": args.assignments}, ensure_ascii=False))
            return 0
        config = load_config(args.config, args.set)
        if args.command == "show":
            print(json.dumps({"file": args.config.name if args.config.is_file() else None, "filters": config},
                             indent=2, ensure_ascii=False))
            return 0
        if args.command == "check":
            out = []
            for job in _load_jobs(args.results):
                if not isinstance(job, dict):
                    continue
                result = screen(job, config, args.today)
                result.pop("filter_facts")
                out.append({"title": job.get("title"), "company": job.get("company"), "url": job.get("url"), **result})
            print(json.dumps(out, indent=2, ensure_ascii=False))
            return 0
        # rescreen
        from rank_state import load_state, save_state  # same folder; kept local so check/show need no state
        doc, seen = load_state(args.state)
        counts = rescreen(seen, config, args.today)
        if args.write and counts["updated"]:
            save_state(args.state, doc)
        print(json.dumps({"written": bool(args.write and counts["updated"]), **counts}))
        return 0
    except ValueError as exc:
        print(f"job_filters: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
