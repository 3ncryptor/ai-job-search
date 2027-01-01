#!/usr/bin/env python3
"""Company job feeds: read the public job boards of companies you choose.

Greenhouse, Lever and Ashby each publish a JSON API for the job board on a
company's careers page. Those APIs need no sign-in, are meant to be read by
other sites, and carry fields a scraped search page often lacks: workplace
type, employment type and, where the company publishes it, the pay range. The
companies come from your own watchlist, job_watchlist.json (copied from
job_watchlist.example.json, gitignored), so the leads are the companies' own
postings rather than a board's copy of them.

The output follows the portal-skill contract in .claude/commands/add-portal.md,
so `/scrape` can treat this like any portal CLI:

  python3 tools/company_feeds.py init
  python3 tools/company_feeds.py search [--query TEXT] [--jobage DAYS] [--company NAME]
                                        [--page N] [--limit N] [--format json|table|plain]
  python3 tools/company_feeds.py detail <result id | posting url> [--format json|plain]

`search` prints {"meta": {...}, "results": [...]}; every result has id, title,
company, location, date and url (null when the board does not say), plus
workplace_type, employment_type, salary and description, which the user's
filters read (FILTERS.md). `detail` adds what a board only gives per posting
(Greenhouse's pay range). Errors go to stderr as {"error", "code"}, exit 1.

What reaches the output is gated the way every portal's is: descriptions are
reduced to visible text by tools/posting_guard.py, and a posting whose page
hid content from its reader carries the gate's verdict in `posting_guard`.
Requests go only to the three board APIs, each path is checked against the
host's robots.txt first (tools/robots_check.py), redirects to another host are
refused, and 429/5xx answers are retried with backoff. Stdlib only.
"""

import argparse
import html
import http.client
import json
import math
import os
import random
import re
import shutil
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import posting_guard  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
WATCHLIST = ROOT / "job_watchlist.json"
EXAMPLE = ROOT / "job_watchlist.example.json"

USER_AGENT = "Mozilla/5.0 (compatible; company-feeds-cli/1.0)"
TIMEOUT = 20
# A Greenhouse board lists every posting's full description (content=true).
MAX_BYTES = 50 * 1024 * 1024
MAX_RETRY_AFTER = 60
MAX_ATTEMPTS = 6
MAX_BOARD_SECONDS = 120  # retries stop once one board has taken this long
MAX_DESCRIPTION = 20_000
MAX_FIELD = 300  # title, location, team
MAX_URL = 2048
MAX_MARKUP = 200_000  # the gate's input; a posting is far shorter
MAX_JSON_DEPTH = 64  # a board's JSON nests a few levels; a deeper one is refused, not parsed
_JSON_STRING = re.compile(r'"(?:[^"\\]|\\.)*"')
_BRACKET = re.compile(r"[\[\]{}]")

ATS_NAMES = ("greenhouse", "lever", "ashby")
LEVER_REGIONS = {"global": "api.lever.co", "eu": "api.eu.lever.co"}
API_HOSTS = {"boards-api.greenhouse.io", "api.ashbyhq.com", *LEVER_REGIONS.values()}
# A board name becomes one path segment of a fixed API URL, so it may hold
# nothing that could add a segment, a query or an escape.
SLUG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
JOB_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,63}$")
RESULT_ID = re.compile(r"^(greenhouse|lever|ashby):([A-Za-z0-9][A-Za-z0-9._-]{0,99}):([A-Za-z0-9][A-Za-z0-9-]{0,63})$")

PERIOD_WORDS = (("hour", r"\bhour(?:ly)?\b"), ("day", r"\b(?:day|daily)\b"), ("week", r"\bweek(?:ly)?\b"),
                ("month", r"\bmonth(?:ly)?\b"), ("year", r"\b(?:year(?:ly)?|annual(?:ly)?|annum)\b"))
LEVER_INTERVALS = {"per-year-salary": "year", "per-month-salary": "month", "per-week-salary": "week",
                   "per-day-wage": "day", "per-hour-wage": "hour"}
ASHBY_INTERVALS = {"1 YEAR": "year", "1 MONTH": "month", "1 WEEK": "week", "1 DAY": "day", "1 HOUR": "hour"}
ASHBY_EMPLOYMENT = {"intern": "internship", "fulltime": "full_time", "parttime": "part_time",
                    "contract": "contract", "temporary": "contract"}
COMMITMENT = (("internship", r"\bintern(?:ship)?s?\b"), ("part_time", r"\bpart[- ]?time\b"),
              ("full_time", r"\bfull[- ]?time\b|\bpermanent\b"), ("freelance", r"\bfreelance\b"),
              ("contract", r"\bcontract(?:or)?\b|\btemporary\b"))
# Where a Lever or Ashby posting may link; a Greenhouse posting may link to
# the company's own careers site, so any clean https URL is kept there.
POSTING_HOSTS = {"lever": {"jobs.lever.co", "jobs.eu.lever.co"}, "ashby": {"jobs.ashbyhq.com"}}
WORKPLACES = {"remote": "remote", "hybrid": "hybrid", "onsite": "onsite", "on-site": "onsite", "office": "onsite"}


class FeedError(Exception):
    """A board could not be read; the message is safe to show the user."""


class HttpStatus(Exception):
    def __init__(self, code: int, retry_after: float | None = None):
        super().__init__(f"HTTP {code}")
        self.code = code
        self.retry_after = retry_after


def _retry_after(value) -> float | None:
    """Seconds from a Retry-After header given in seconds; the date form is ignored."""
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return None
    return min(float(MAX_RETRY_AFTER), seconds) if math.isfinite(seconds) and seconds >= 0 else None


# --------------------------------------------------------------------------- watchlist

def validate_entries(raw) -> list:
    if not isinstance(raw, list):
        raise ValueError("the watchlist's companies must be a list")
    entries, seen = [], set()
    for index, item in enumerate(raw, 1):
        where = f"company {index}"
        if not isinstance(item, dict):
            raise ValueError(f"{where} must be an object with name, ats and slug")
        name = item.get("name")
        if not isinstance(name, str) or not name.strip() or len(name) > 200:
            raise ValueError(f"{where} needs a name")
        ats = item.get("ats")
        if ats not in ATS_NAMES:
            raise ValueError(f"{where} ({name}): ats must be one of {list(ATS_NAMES)}")
        slug = item.get("slug")
        if not isinstance(slug, str) or not SLUG.match(slug):
            raise ValueError(f"{where} ({name}): slug must be the board name from its URL "
                             "(letters, digits, '.', '_' or '-', up to 100 characters)")
        region = item.get("region", "global")
        if ats == "lever" and not (isinstance(region, str) and region in LEVER_REGIONS):
            raise ValueError(f"{where} ({name}): region must be 'global' or 'eu'")
        if ats != "lever" and region != "global":
            raise ValueError(f"{where} ({name}): only a Lever board takes a region")
        if (ats, slug.lower()) in seen:
            raise ValueError(f"{where} ({name}): {ats} board {slug!r} is listed twice")
        seen.add((ats, slug.lower()))
        entries.append({"name": name.strip(), "ats": ats, "slug": slug, "region": region})
    return entries


def load_watchlist(path: Path) -> list:
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ValueError(f"no watchlist at {path}; run `python3 tools/company_feeds.py init`, "
                         "then add companies to it") from None
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read {path}: {exc}") from exc
    if not isinstance(doc, dict):
        raise ValueError(f"{path} must hold an object with a companies list")
    return validate_entries(doc.get("companies", []))


def feed_url(entry: dict) -> str:
    slug = entry["slug"]
    if entry["ats"] == "greenhouse":
        return f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true"
    if entry["ats"] == "lever":
        return f"https://{LEVER_REGIONS[entry['region']]}/v0/postings/{slug}?mode=json"
    return f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true"


# --------------------------------------------------------------------------- fetching

class _SameHostRedirect(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only to the same host over https, and only where robots.txt allows."""

    def __init__(self, check=None):
        super().__init__()
        self._check = check

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old, new = urlsplit(req.full_url), urlsplit(newurl)
        if new.scheme != "https" or new.hostname != old.hostname:
            raise FeedError(f"refused a redirect to another host ({new.hostname or 'none'})")
        if self._check:
            self._check(newurl)  # raises FeedError when robots.txt disallows the new path
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class Fetcher:
    """GET a board API URL as JSON, within the rules in the module docstring."""

    def __init__(self, robots=None, sleep=time.sleep, timeout: float = TIMEOUT, clock=time.monotonic):
        if robots is None:
            import robots_check  # curl-based; imported only when the network is used
            robots = robots_check.gate
        self._robots = robots
        self._sleep = sleep
        self._timeout = timeout
        self._clock = clock
        self._verdicts: dict = {}
        self._opener = urllib.request.build_opener(_SameHostRedirect(self._allowed))

    def _open(self, url: str) -> bytes:
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                body = response.read(MAX_BYTES + 1)
        except urllib.error.HTTPError as exc:
            raise HttpStatus(exc.code, _retry_after(exc.headers.get("Retry-After") if exc.headers else None)) from None
        if len(body) > MAX_BYTES:
            raise FeedError(f"response larger than {MAX_BYTES // (1024 * 1024)} MiB")
        return body

    def _allowed(self, url: str) -> None:
        parts = urlsplit(url)
        key = (parts.hostname, parts.path)
        if key not in self._verdicts:
            self._verdicts[key] = self._robots(url)
        code, message = self._verdicts[key]
        if code != 0:
            # UNCONFIRMED means robots.txt couldn't be read (a network error, say), not that it said no.
            if message.startswith("UNCONFIRMED"):
                raise FeedError(f"couldn't read {parts.hostname}'s robots.txt, so the board wasn't read ({message})")
            raise FeedError(f"{parts.hostname}'s robots.txt does not allow this request ({message})")

    def __call__(self, url: str):
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.hostname not in API_HOSTS:
            raise FeedError(f"{parts.hostname or url} is not a board API this tool reads")
        self._allowed(url)
        last, started = "no attempt", self._clock()
        for attempt in range(MAX_ATTEMPTS):
            wait = None
            try:
                body = self._open(url)
                break
            except HttpStatus as exc:
                if exc.code == 404:
                    return None
                if exc.code != 429 and exc.code < 500:
                    raise FeedError(f"HTTP {exc.code}") from None
                last, wait = f"HTTP {exc.code}", exc.retry_after
            except (http.client.HTTPException, OSError) as exc:  # OSError covers URLError, timeouts, TLS
                last = f"network error ({getattr(exc, 'reason', None) or type(exc).__name__})"
            if wait is None:
                wait = min(30.0, 2 ** attempt) + random.uniform(0, 1)
            if attempt + 1 == MAX_ATTEMPTS or self._clock() - started + wait > MAX_BOARD_SECONDS:
                raise FeedError(f"{last} after {attempt + 1} attempt{'s' if attempt else ''}")
            self._sleep(wait)
        try:
            text = body.decode("utf-8")
            if _nesting(text) > MAX_JSON_DEPTH:
                raise ValueError("too deeply nested")
            return json.loads(text)
        except (UnicodeDecodeError, ValueError, RecursionError):  # JSONDecodeError is a ValueError
            raise FeedError("the board's response is not JSON") from None


def _nesting(text: str) -> int:
    """How deeply a JSON text's arrays and objects nest, brackets inside strings not counted.

    Python 3.14 parses thousands of levels without a RecursionError, so a hostile board's
    "[[[[..." would be handed on; no real job board nests more than a few levels."""
    depth = deepest = 0
    for bracket in _BRACKET.findall(_JSON_STRING.sub("", text)):
        depth += 1 if bracket in "[{" else -1
        deepest = max(deepest, depth)
    return deepest


# --------------------------------------------------------------------------- parsing

def _clean(value) -> str | None:
    """Plain text with invisible characters removed, or None."""
    if not isinstance(value, str):
        return None
    text = " ".join(posting_guard.clean_text(value)[0].split())[:MAX_FIELD].strip()
    return text or None


def _description(markup: str | None, plain: str | None) -> tuple[str | None, str | None]:
    """(visible text, guard verdict when it flagged something)."""
    if markup and markup.strip():
        text, findings = posting_guard.guard(markup[:MAX_MARKUP], "html")
    elif plain and plain.strip():
        text, findings = posting_guard.guard(plain[:MAX_MARKUP], "text")
    else:
        return None, None
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text).strip()[:MAX_DESCRIPTION] or None
    verdict = findings.get("verdict", "")
    return text, verdict if verdict.startswith("posting_guard: ⚠") else None


def _date(value) -> str | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        try:
            return datetime.fromtimestamp(value / 1000, tz=timezone.utc).date().isoformat()  # Lever: ms
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).date().isoformat()
        except ValueError:
            return None
    return None


def _number(value) -> float | None:
    # json.loads accepts NaN and Infinity, which no pay range means.
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        return None
    return float(value)


def _format_amount(value: float) -> str:
    return f"{value:,.0f}" if value == int(value) else f"{value:,.2f}"


def pay_text(low, high, currency, period) -> str | None:
    """'INR 60,000 - 75,000 per month', the shape job_filters reads from a salary field."""
    low, high = _number(low), _number(high)
    if not isinstance(currency, str) or not re.fullmatch(r"[A-Za-z]{3}", currency or ""):
        return None
    if low is None and high is None:
        return None
    low = high if low is None else low
    high = low if high is None else high
    if high < low:
        low, high = high, low
    amount = _format_amount(low) if low == high else f"{_format_amount(low)} - {_format_amount(high)}"
    return f"{currency.upper()} {amount}" + (f" per {period}" if period else "")


def _period_from_words(text) -> str | None:
    for name, pattern in PERIOD_WORDS:
        if isinstance(text, str) and re.search(pattern, text, re.I):
            return name
    return None


def _match_type(text, table) -> str | None:
    for name, pattern in table:
        if isinstance(text, str) and re.search(pattern, text, re.I):
            return name
    return None


def _posting_url(entry: dict, job_id: str, url) -> str:
    """The board's link when it is a clean https URL it may give, else the posting's page on the board."""
    if (isinstance(url, str) and len(url) <= MAX_URL and not re.search(r"[\s\x00-\x1f\x7f]", url)
            and posting_guard.clean_text(url)[0] == url):
        parts = urlsplit(url)
        allowed = POSTING_HOSTS.get(entry["ats"])
        if parts.scheme == "https" and parts.hostname and (allowed is None or parts.hostname in allowed):
            return url
    if entry["ats"] == "greenhouse":
        return f"https://job-boards.greenhouse.io/{entry['slug']}/jobs/{job_id}"
    if entry["ats"] == "lever":
        host = "jobs.eu.lever.co" if entry.get("region") == "eu" else "jobs.lever.co"
        return f"https://{host}/{entry['slug']}/{job_id}"
    return f"https://jobs.ashbyhq.com/{entry['slug']}/{job_id}"


def _result(entry, job_id, title, url, location, posted, workplace, employment, salary, description, team):
    # The id ends up in the result id, which a later `detail` call is built
    # from, so it must be a plain board id like every real one.
    if isinstance(job_id, bool) or not isinstance(job_id, (str, int)) or not JOB_ID.match(str(job_id)):
        raise ValueError("posting has no plain id")
    title = _clean(title)
    if not title:
        raise ValueError("posting has no title")
    url = _posting_url(entry, str(job_id), url)
    text, verdict = description
    result = {
        "id": f"{entry['ats']}:{entry['slug']}:{job_id}",
        "title": title,
        "company": entry["name"],
        "location": _clean(location),
        "date": posted,
        "url": url,
        "workplace_type": workplace,
        "employment_type": employment,
        "salary": salary,
        "description": text,
        "team": _clean(team),
        "ats": entry["ats"],
    }
    if verdict:
        result["posting_guard"] = verdict
    return result


def _greenhouse_pay(job: dict) -> str | None:
    for band in job.get("pay_input_ranges") or []:
        if not isinstance(band, dict):
            continue
        low, high = _number(band.get("min_cents")), _number(band.get("max_cents"))
        text = pay_text(None if low is None else low / 100, None if high is None else high / 100,
                        band.get("currency_type"), _period_from_words(band.get("title")))
        if text:
            return text
    return None


def parse_greenhouse_job(job: dict, entry: dict) -> dict:
    location = (job.get("location") or {}).get("name") if isinstance(job.get("location"), dict) else None
    teams = [d.get("name") for d in job.get("departments") or [] if isinstance(d, dict) and d.get("name")]
    content = job.get("content")
    # Greenhouse sends the description HTML entity-encoded once more.
    markup = html.unescape(content) if isinstance(content, str) else None
    # Only first_published is a posting date; updated_at moves on every edit.
    return _result(entry, job.get("id"), job.get("title"), job.get("absolute_url"), location,
                   _date(job.get("first_published")), None, None, _greenhouse_pay(job),
                   _description(markup, None), ", ".join(teams) or None)


def parse_lever_job(job: dict, entry: dict) -> dict:
    categories = job.get("categories") if isinstance(job.get("categories"), dict) else {}
    markup = None
    if isinstance(job.get("description"), str) and job["description"].strip():
        parts = [job["description"]]
        for block in job.get("lists") or []:
            if isinstance(block, dict):
                heading = html.escape(str(block.get("text") or ""))
                parts.append(f"<h3>{heading}</h3><ul>{block.get('content') or ''}</ul>")
        if isinstance(job.get("additional"), str):
            parts.append(job["additional"])
        markup = "\n".join(parts)
    plain = "\n".join(p for p in (job.get("descriptionPlain"), job.get("additionalPlain")) if isinstance(p, str))
    salary = None
    band = job.get("salaryRange")
    if isinstance(band, dict):
        salary = pay_text(band.get("min"), band.get("max"), band.get("currency"),
                          LEVER_INTERVALS.get(band.get("interval")))
    workplace = WORKPLACES.get(str(job.get("workplaceType") or "").lower())
    return _result(entry, job.get("id"), job.get("text"), job.get("hostedUrl"), categories.get("location"),
                   _date(job.get("createdAt")), workplace, _match_type(categories.get("commitment"), COMMITMENT),
                   salary, _description(markup, plain or None), categories.get("team"))


def parse_ashby_job(job: dict, entry: dict) -> dict:
    places = [job.get("location")] + [s.get("location") for s in job.get("secondaryLocations") or []
                                      if isinstance(s, dict)]
    location = "; ".join(p for p in places if isinstance(p, str) and p.strip()) or None
    salary = None
    compensation = job.get("compensation") if isinstance(job.get("compensation"), dict) else {}
    for part in compensation.get("summaryComponents") or []:
        if isinstance(part, dict) and part.get("compensationType") == "Salary":
            salary = pay_text(part.get("minValue"), part.get("maxValue"), part.get("currencyCode"),
                              ASHBY_INTERVALS.get(part.get("interval")))
            if salary:
                break
    workplace = WORKPLACES.get(str(job.get("workplaceType") or "").lower())  # Remote, Hybrid, OnSite
    if workplace is None and job.get("isRemote") is True:
        workplace = "remote"
    employment = ASHBY_EMPLOYMENT.get(str(job.get("employmentType") or "").lower())
    team = job.get("team") or job.get("department")
    return _result(entry, job.get("id"), job.get("title"), job.get("jobUrl"), location,
                   _date(job.get("publishedAt")), workplace, employment, salary,
                   _description(job.get("descriptionHtml"), job.get("descriptionPlain")), team)


def _board_jobs(entry: dict, data) -> list:
    """The raw posting objects of one board response."""
    if entry["ats"] == "lever":
        return data if isinstance(data, list) else []
    jobs = data.get("jobs") if isinstance(data, dict) else None
    if not isinstance(jobs, list):
        return []
    if entry["ats"] == "ashby":
        return [j for j in jobs if isinstance(j, dict) and j.get("isListed", True) is not False]
    return jobs


PARSERS = {"greenhouse": parse_greenhouse_job, "lever": parse_lever_job, "ashby": parse_ashby_job}


def parse_board(entry: dict, data) -> list:
    results = []
    for job in _board_jobs(entry, data):
        if not isinstance(job, dict):
            continue
        try:
            results.append(PARSERS[entry["ats"]](job, entry))
        except (ValueError, TypeError, AttributeError):
            continue  # one malformed posting never costs the rest of the board
    return results


# --------------------------------------------------------------------------- commands

def _matches(result: dict, words: list) -> bool:
    """Every word, as a whole word (a plural counts): "intern" is not "Internal"."""
    haystack = f"{result['title']} {result.get('team') or ''}".lower()
    return all(re.search(rf"(?<!\w){re.escape(word)}(?:e?s)?(?!\w)", haystack) for word in words)


def _terms(query) -> list:
    """Each query term as its list of words; a term of only quotes or spaces is dropped."""
    queries = [query] if isinstance(query, str) else list(query or [])
    terms = []
    for text in queries:
        words = [w for w in re.sub(r"[\"'“”‘’]", " ", text).lower().split() if w]
        if words and words not in terms:
            terms.append(words)
    return terms


def _recent(result: dict, jobage, today: date) -> bool:
    if jobage is None or not result["date"]:
        return True  # an undated posting is kept for the user's own check
    return (today - date.fromisoformat(result["date"])).days <= jobage


def search(entries, fetch, query=None, jobage=None, company=None, page=1, limit=None, today=None):
    """(results for the page, [{company, error}] for boards that could not be read).

    `query` is one term or a list of them. A posting matches when every word
    of any one term is in it, and lists those terms in `matched_terms`, so one
    run reads each board once however many terms there are.
    """
    today = today or date.today()
    if company:
        wanted = company.casefold()
        entries = [e for e in entries if wanted in (e["name"].casefold(), e["slug"].casefold())]
        if not entries:
            raise ValueError(f"{company!r} is not on your watchlist")
    terms = _terms(query)
    results, skipped = [], []
    for entry in entries:
        try:
            data = fetch(feed_url(entry))
        except FeedError as exc:
            skipped.append({"company": entry["name"], "error": str(exc)})
            continue
        if data is None:
            error = f"{entry['ats']} board {entry['slug']!r} not found (check the slug)"
            skipped.append({"company": entry["name"], "error": error})
            continue
        for result in parse_board(entry, data):
            if not _recent(result, jobage, today):
                continue
            if terms:
                matched = [" ".join(t) for t in terms if _matches(result, t)]
                if not matched:
                    continue
                result["matched_terms"] = matched
            results.append(result)
    results.sort(key=lambda r: (r["company"].casefold(), r["title"].casefold()))
    results.sort(key=lambda r: r["date"] or "", reverse=True)  # stable: newest first, undated last
    if limit:
        start = (page - 1) * limit
        results = results[start:start + limit]
    return results, skipped


def parse_posting_url(url: str) -> tuple[dict, str]:
    """(watchlist-style entry, job id) for a posting URL on one of the three boards."""
    parts = urlsplit(url if isinstance(url, str) else "")
    segments = [s for s in parts.path.split("/") if s]
    host = (parts.hostname or "").lower()
    if parts.scheme == "https" and len(segments) >= 2:  # a tracking ?query or #fragment is ignored
        if host in ("boards.greenhouse.io", "job-boards.greenhouse.io") and len(segments) == 3 \
                and segments[1] == "jobs" and segments[2].isdigit():
            ats, slug, job_id, region = "greenhouse", segments[0], segments[2], "global"
        elif host in ("jobs.lever.co", "jobs.eu.lever.co") and len(segments) in (2, 3):
            ats, slug, job_id = "lever", segments[0], segments[1]
            region = "eu" if host == "jobs.eu.lever.co" else "global"
        elif host == "jobs.ashbyhq.com" and len(segments) in (2, 3):
            ats, slug, job_id, region = "ashby", segments[0], segments[1], "global"
        else:
            ats = None
        if ats and SLUG.match(slug) and JOB_ID.match(job_id):
            return {"name": slug, "ats": ats, "slug": slug, "region": region}, job_id
    raise ValueError("not a result id or a Greenhouse, Lever or Ashby posting URL")


def _entry_for_id(value: str, known: list) -> tuple[dict, str]:
    """(entry, job id) for a result id such as greenhouse:acme:4001."""
    ats, slug, job_id = RESULT_ID.match(value).groups()
    for entry in known:
        if entry["ats"] == ats and entry["slug"].lower() == slug.lower():
            return dict(entry, region_known=True), job_id
    return {"name": slug, "ats": ats, "slug": slug, "region": "global"}, job_id


def detail(target: str, fetch, known=None) -> dict | None:
    """One posting, by result id or posting URL, with every field its board gives; None when it is gone.

    A Greenhouse posting's own URL is often on the company's site, so its
    result id is the reliable handle. `known` is the watchlist, for names and
    a Lever board's region.
    """
    known = known or []
    if isinstance(target, str) and RESULT_ID.match(target):
        entry, job_id = _entry_for_id(target, known)
    else:
        entry, job_id = parse_posting_url(target)
        match = _entry_for_id(f"{entry['ats']}:{entry['slug']}:{job_id}", known)[0]
        entry["name"] = match["name"]
        entry["region_known"] = True  # the URL itself names the region
    if entry["ats"] == "greenhouse":
        data = fetch(f"https://boards-api.greenhouse.io/v1/boards/{entry['slug']}/jobs/{job_id}?pay_transparency=true")
        if not isinstance(data, dict):
            return None
        try:
            return parse_greenhouse_job(data, entry)
        except (ValueError, TypeError, AttributeError):
            return None
    data = fetch(feed_url(entry))
    if data is None and entry["ats"] == "lever" and entry["region"] == "global" and not entry.get("region_known"):
        entry["region"] = "eu"  # an id alone can't say where the board is hosted
        data = fetch(feed_url(entry))
    for job in _board_jobs(entry, data) if data is not None else []:
        if isinstance(job, dict) and str(job.get("id")) == job_id:
            results = parse_board(entry, [job] if entry["ats"] == "lever" else {"jobs": [job]})
            return results[0] if results else None
    return None


# --------------------------------------------------------------------------- output

def _plain(result: dict) -> str:
    lines = [f"{result['title']} - {result['company']}",
             f"  {result['location'] or 'location not stated'} | posted {result['date'] or 'date not stated'}"]
    for label, key in (("workplace", "workplace_type"), ("type", "employment_type"), ("pay", "salary")):
        if result.get(key):
            lines.append(f"  {label}: {result[key]}")
    lines.append(f"  {result['url']}")
    if result.get("posting_guard"):
        lines.append(f"  {result['posting_guard']}")
    return "\n".join(lines)


def _table(results: list) -> str:
    rows = [("DATE", "COMPANY", "TITLE", "LOCATION", "PAY")]
    for r in results:
        rows.append((r["date"] or "-", r["company"], r["title"], r["location"] or "-", r["salary"] or "-"))
    widths = [min(40, max(len(row[i]) for row in rows)) for i in range(5)]
    return "\n".join("  ".join(cell[:widths[i]].ljust(widths[i]) for i, cell in enumerate(row)).rstrip()
                     for row in rows)


class _ArgumentError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message):  # the contract wants JSON on stderr, not argparse's usage text
        raise _ArgumentError(message)


def _positive(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return value


def _not_negative(text: str) -> int:
    value = int(text)
    if value < 0:
        raise argparse.ArgumentTypeError("must be 0 or more")
    return value


def _fail(message: str, code: str) -> int:
    print(json.dumps({"error": message, "code": code}, ensure_ascii=False), file=sys.stderr)
    return 1


def _force_utf8_output() -> None:
    """Write UTF-8 whatever the host's default encoding is (see robots_check.py)."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)  # absent on a StringIO under test
        if reconfigure:
            reconfigure(encoding="utf-8")


def _known(path: Path) -> list:
    """The watchlist if there is a readable one: detail works without it."""
    try:
        return load_watchlist(path)
    except ValueError:
        return []


def main(argv=None, fetch=None, today=None) -> int:
    _force_utf8_output()
    parser = _Parser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True, parser_class=_Parser)
    sub.add_parser("init", help="copy job_watchlist.example.json to job_watchlist.json")
    s = sub.add_parser("search", help="list postings from every board on the watchlist")
    s.add_argument("--watchlist", type=Path, default=None)
    s.add_argument("--company", help="read only this company's board (its name or slug)")
    s.add_argument("--query", "-q", action="append", default=[],
                   help="every word must appear in the title or team; repeat for more terms (any one may match)")
    s.add_argument("--jobage", type=_not_negative, help="posted within this many days (undated postings are kept)")
    s.add_argument("--page", type=_positive, default=1)
    s.add_argument("--limit", "-n", type=_positive)
    s.add_argument("--format", choices=("json", "table", "plain"), default="json")
    d = sub.add_parser("detail", help="one posting, with the fields its board gives only per posting")
    d.add_argument("target", metavar="id|url")
    d.add_argument("--watchlist", type=Path, default=None)
    d.add_argument("--format", choices=("json", "plain"), default="json")
    try:
        args = parser.parse_args(argv)
    except _ArgumentError as exc:
        return _fail(str(exc), "BAD_ARGUMENT")

    if args.command == "init":
        if WATCHLIST.exists():
            return _fail(f"{WATCHLIST.name} already exists; edit it instead", "WATCHLIST")
        shutil.copyfile(EXAMPLE, WATCHLIST)
        print(f"Created {WATCHLIST.name}. Add each company as "
              '{"name": "...", "ats": "greenhouse|lever|ashby", "slug": "..."} - see COMPANY_FEEDS.md.')
        return 0

    watchlist = args.watchlist or WATCHLIST
    fetch = fetch or Fetcher()
    if args.command == "detail":
        try:
            result = detail(args.target, fetch, known=_known(watchlist))
        except ValueError as exc:
            return _fail(str(exc), "BAD_URL")
        except FeedError as exc:
            return _fail(str(exc), "FETCH")
        if args.format == "plain":
            print(_plain(result) if result else "Posting not found (closed or removed).")
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    if args.page > 1 and not args.limit:
        return _fail("--page needs --limit", "BAD_ARGUMENT")
    try:
        entries = load_watchlist(watchlist)
    except ValueError as exc:
        return _fail(str(exc), "WATCHLIST")
    if not entries:
        return _fail(f"{watchlist.name} lists no companies yet; see COMPANY_FEEDS.md", "WATCHLIST")
    try:
        results, skipped = search(entries, fetch, query=args.query, jobage=args.jobage, company=args.company,
                                  page=args.page, limit=args.limit, today=today)
    except ValueError as exc:
        return _fail(str(exc), "WATCHLIST")
    if args.format == "table":
        print(_table(results))
    elif args.format == "plain":
        print("\n\n".join(_plain(r) for r in results) or "No postings.")
    else:
        meta = {"count": len(results), "page": args.page, "skipped": skipped}
        print(json.dumps({"meta": meta, "results": results}, ensure_ascii=False, indent=2))
    for item in skipped:
        print(f"company_feeds: skipped {item['company']}: {item['error']}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
