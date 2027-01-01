#!/usr/bin/env python3
"""The scheduled job search: find, deduplicate, filter and score, without a chat.

`/scrape` is driven by a model one command at a time. This runs the same
steps from a schedule (cron or launchd), on your laptop, with plain Python
where it can:

  1. sources   your company feeds (tools/company_feeds.py) and the portal CLIs
               switched on in pipeline_settings.json, once per search term
  2. dedupe    against job_scraper/seen_jobs.json and the tracker, the way
               `scrape_state.py candidates` does; a portal's `detail` is fetched
               only for new postings, at most max_details_per_run of them
  3. store     through `scrape_state.py store`: your filters label every posting
               and, with fit_profile.json, a keyword fit score is added
  4. reading   optional and off by default: for new postings that passed your
               filters, Claude Code reads the gated posting text for required
               and nice-to-have skills (`claude -p`, your own sign-in, no API
               key), which turns the fit score's basis to "jd"

Optional and off by default, also through `claude -p`:

  web search   a source next to the feeds and portals: Claude Code searches
               the web with your search terms and filters (tools/web_search.py),
               as `/scrape` does for boards without a portal CLI, so postings on
               company career pages reach the run too
  ranking      after the store and readings: Claude Code scores the new jobs
               that passed your filters on /rank's four dimensions and gates
               (tools/auto_rank.py), best keyword match first, and
               `rank_state.py apply` stores the scores exactly as /rank does

Every setting lives in pipeline_settings.json (copied from
pipeline_settings.example.json, gitignored): the search terms, which sources
run and with which portal flags, how many details and readings a run may do,
and the fit bands. Nothing in a run sends, applies or posts anything. A run
writes job_scraper/last_run.json with what it did, and holds a lock so two
runs never overlap.

Usage:
  python3 tools/pipeline.py init
  python3 tools/pipeline.py run [--dry-run]
  python3 tools/pipeline.py check
  python3 tools/pipeline.py schedule [--every-hours N]

Stdlib only.
"""

import argparse
import contextlib
import functools
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import alerts  # noqa: E402
import auto_rank  # noqa: E402
import company_feeds  # noqa: E402
import fit_score  # noqa: E402
import job_filters  # noqa: E402
import notion_store  # noqa: E402
import outreach  # noqa: E402
import scrape_state  # noqa: E402
import web_search  # noqa: E402
from job_key import make_key  # noqa: E402
from rank_state import load_state, save_state, tracker_pairs  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SETTINGS = ROOT / "pipeline_settings.json"
EXAMPLE = ROOT / "pipeline_settings.example.json"

# Added to reading.command in code, so no setting can loosen them: Claude Code
# reads posting text with no tools and no MCP servers. If an older Claude Code
# doesn't know a flag, the call fails and the reading is skipped, never run
# without them.
CLAUDE_HARDENING = ["--strict-mcp-config", "--disallowedTools",
                    "Bash Edit Write MultiEdit NotebookEdit Read Glob Grep WebFetch WebSearch Task TodoWrite"]
# The web search may use the web and nothing else: no shell, no files, no MCP servers.
SEARCH_HARDENING = ["--strict-mcp-config", "--allowedTools", "WebSearch WebFetch", "--disallowedTools",
                    "Bash Edit Write MultiEdit NotebookEdit Read Glob Grep Task TodoWrite"]
# Each step that starts Claude Code: its settings block and the flags added to its command.
CLAUDE_STEPS = {"reading": CLAUDE_HARDENING, "web_search": SEARCH_HARDENING, "ranking": CLAUDE_HARDENING,
                "tailoring": CLAUDE_HARDENING}
FORBIDDEN_COMMAND_FLAGS = ("dangerously", "permission", "allowedtools", "add-dir", "mcp-config", "settings")
PORTAL_TIMEOUT = 120
PORTAL_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
# The portal flags a search may set, by settings key. Values are passed as
# separate arguments, never through a shell, and may not start with "-".
VALUE_FLAGS = {"location": "--location", "type": "--type", "seniority": "--seniority", "remote": "--remote",
               "sort": "--sort"}
BOOL_FLAGS = {"worldwide": "--worldwide", "exclude_worldwide": "--exclude-worldwide"}
# What each shipped portal's CLI takes (its SKILL.md); its CLI refuses any other flag.
PORTAL_KEYS = {
    "himalayas-search": {"location", "type", "seniority", "sort", "worldwide", "exclude_worldwide"},
    "linkedin-search": {"location", "remote"},
}
PORTAL_REQUIRED = {"linkedin-search": {"location"}}
EMPLOYMENT = (("internship", r"\bintern(?:ship)?\b"), ("part_time", r"\bpart[- ]?time\b"),
              ("full_time", r"\bfull[- ]?time\b"), ("freelance", r"\bfreelance\b"),
              ("contract", r"\bcontract(?:or)?\b|\btemporary\b"))


# Defaults; the user's pipeline_settings.json is merged over them, so it can
# leave out what it doesn't change. pipeline_settings.example.json matches these.
DEFAULT_SETTINGS = {
    "queries": [],
    "jobage_days": 14,
    "company_feeds": {"enabled": True},
    "portals": {
        "himalayas-search": {"enabled": True, "searches": [{"type": "Intern"}]},
        # LinkedIn's terms forbid automated access: off until the user turns it on.
        "linkedin-search": {"enabled": False, "searches": [{"location": "Remote"}]},
    },
    "limit_per_search": 20,
    "max_details_per_run": 30,
    "fit_bands": {"high": 70, "medium": 40},
    "reading": {
        "enabled": False,
        "min_fit_score": 0,
        "max_per_run": 15,
        "timeout_seconds": 180,
        "command": ["claude", "-p", "--output-format", "text", "--max-turns", "1"],
    },
    # Claude Code searches the web as one more source (tools/web_search.py). It runs once a run,
    # with many turns, so it is off until the user turns it on.
    "web_search": {
        "enabled": False,
        "max_results": 20,
        "timeout_seconds": 600,
        "command": ["claude", "-p", "--output-format", "text", "--max-turns", "40"],
    },
    # Claude Code ranks new jobs that passed your filters, as /rank does (tools/auto_rank.py):
    # one call per job, best keyword match first, at most max_per_run a run.
    "ranking": {
        "enabled": False,
        "min_fit_score": 0,
        "max_per_run": 10,
        "timeout_seconds": 180,
        "command": ["claude", "-p", "--output-format", "text", "--max-turns", "1"],
    },
    # Push to the Notion database after each run (tools/notion_store.py; needs NOTION_TOKEN and setup).
    "notion": {"enabled": False, "include_failed": False},
    # Claude Code rewords a tailored CV (tools/persona_cv.py) when you build one, with no tools and
    # only your persona; every rewrite is checked against what you wrote. Off until you turn it on.
    "tailoring": {
        "enabled": False,
        "timeout_seconds": 180,
        "command": ["claude", "-p", "--output-format", "text", "--max-turns", "1"],
    },
    # Cold emails and referral asks (tools/outreach.py): when a follow-up is due, how many, and a
    # daily cap on first emails you mark sent. Nothing is ever sent for you.
    "outreach": dict(outreach.DEFAULTS),
    # A message to your phone (ntfy) and a list on the dashboard when a job passes your filters
    # with a fit score or rank of at least min_score (tools/alerts.py). Off until you turn it on.
    "alerts": dict(alerts.DEFAULTS),
    # The background worker (tools/worker.py): how often it checks Notion for jobs the dashboard
    # queued, how often it runs a search, and the memory it may use before it restarts itself.
    "worker": {"poll_minutes": 15, "pipeline_every_hours": 24, "max_memory_mb": 256},
}


LOCK = ROOT / "job_scraper" / "pipeline.lock"
# /rank's own write-back. It writes only inside the job_scraper/ of the repo it sits in,
# so the ranking step can store scores only in this repo's seen_jobs.json.
RANK_STATE = Path(__file__).resolve().parent / "rank_state.py"


class Busy(Exception):
    """Another run holds the lock."""


@dataclass
class Paths:
    settings: Path = SETTINGS
    filters: Path = ROOT / "job_filters.json"
    fit_profile: Path = fit_score.PROFILE
    watchlist: Path = company_feeds.WATCHLIST
    state: Path = scrape_state.STATE
    tracker: Path = scrape_state.TRACKER
    last_run: Path = ROOT / "job_scraper" / "last_run.json"
    lock: Path = LOCK
    portals: Path = ROOT / ".agents" / "skills"
    rubric: Path = auto_rank.RUBRIC


# --------------------------------------------------------------------------- settings

def _int(value, name, low, high, errors):
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        errors.append(f"{name} must be a whole number from {low} to {high}")


def _flag_value(value) -> bool:
    return isinstance(value, str) and 0 < len(value) <= 100 and not value.startswith("-") and "\n" not in value


def _check_command(command, name, errors) -> None:
    # The command runs on a schedule with nobody watching, so it may only be Claude Code,
    # and only with the tools the code gives it.
    if (not isinstance(command, list) or not command or len(command) > 16
            or not all(isinstance(c, str) and c and "\n" not in c for c in command)
            or Path(command[0]).name not in ("claude", "claude.exe")):
        errors.append(f"{name} must be a list starting with the claude command")
    elif any(word in c.lower() for c in command[1:] for word in FORBIDDEN_COMMAND_FLAGS):
        errors.append(f"{name} may not change Claude Code's permissions, tools or settings")


def validate_settings(doc) -> dict:
    """The settings, checked. Raises ValueError naming every problem."""
    if not isinstance(doc, dict):
        raise ValueError("pipeline settings must be a JSON object")
    errors = []
    known = {"_comment", "queries", "jobage_days", "company_feeds", "portals", "limit_per_search",
             "max_details_per_run", "fit_bands", "reading", "web_search", "ranking", "notion", "tailoring",
             "outreach", "alerts", "worker"}
    if set(doc) - known:
        errors.append(f"unknown setting(s): {sorted(set(doc) - known)}")
    queries = doc.get("queries")
    if not isinstance(queries, list) or not all(_flag_value(q) for q in queries) or len(queries) > 30:
        errors.append("queries must be a list of up to 30 search terms (no leading '-')")
    _int(doc.get("jobage_days"), "jobage_days", 1, 90, errors)
    _int(doc.get("limit_per_search"), "limit_per_search", 1, 100, errors)
    _int(doc.get("max_details_per_run"), "max_details_per_run", 0, 500, errors)
    feeds = doc.get("company_feeds")
    if not isinstance(feeds, dict) or not isinstance(feeds.get("enabled"), bool):
        errors.append("company_feeds.enabled must be true or false")
    portals = doc.get("portals")
    if not isinstance(portals, dict):
        errors.append("portals must map a portal name to its settings")
        portals = {}
    for name, cfg in portals.items():
        if not isinstance(name, str) or not PORTAL_NAME.match(name):
            errors.append(f"{name!r} is not a portal name (a folder name under .agents/skills/)")
            continue
        if not isinstance(cfg, dict) or not isinstance(cfg.get("enabled"), bool):
            errors.append(f"portals.{name}.enabled must be true or false")
            continue
        if not cfg["enabled"] and "searches" not in cfg:
            continue
        allowed = PORTAL_KEYS.get(name, set(VALUE_FLAGS) | set(BOOL_FLAGS))
        searches = cfg.get("searches")
        if not isinstance(searches, list) or not searches or len(searches) > 10:
            errors.append(f"portals.{name}.searches must be a list of 1 to 10 searches")
            continue
        for index, search in enumerate(searches, 1):
            if not isinstance(search, dict):
                errors.append(f"portals.{name}.searches[{index}] must be an object")
                continue
            missing = PORTAL_REQUIRED.get(name, set()) - set(search)
            if missing:
                errors.append(f"portals.{name}.searches[{index}] needs {sorted(missing)}")
            for key, value in search.items():
                if key not in allowed:
                    errors.append(f"portals.{name}.searches[{index}].{key} is not a setting {name} takes; "
                                  f"use any of {sorted(allowed)}")
                elif key in BOOL_FLAGS:
                    if not isinstance(value, bool):
                        errors.append(f"portals.{name}.searches[{index}].{key} must be true or false")
                elif key in VALUE_FLAGS:
                    if not _flag_value(value):
                        errors.append(f"portals.{name}.searches[{index}].{key} must be a short value "
                                      "that doesn't start with '-'")
    bands = doc.get("fit_bands")
    if (not isinstance(bands, dict) or set(bands) != {"high", "medium"}
            or not all(isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 100
                       for v in bands.values())
            or bands["medium"] > bands["high"]):
        errors.append("fit_bands must be {\"high\": N, \"medium\": M} with 0 <= M <= N <= 100")
    reading = doc.get("reading")
    if not isinstance(reading, dict):
        errors.append("reading must be an object")
        reading = {}
    if not isinstance(reading.get("enabled"), bool):
        errors.append("reading.enabled must be true or false")
    _int(reading.get("min_fit_score"), "reading.min_fit_score", 0, 100, errors)
    _int(reading.get("max_per_run"), "reading.max_per_run", 0, 200, errors)
    _int(reading.get("timeout_seconds"), "reading.timeout_seconds", 10, 900, errors)
    _check_command(reading.get("command"), "reading.command", errors)
    search = doc.get("web_search")
    if not isinstance(search, dict):
        errors.append("web_search must be an object")
        search = {}
    if not isinstance(search.get("enabled"), bool):
        errors.append("web_search.enabled must be true or false")
    _int(search.get("max_results"), "web_search.max_results", 1, 50, errors)
    _int(search.get("timeout_seconds"), "web_search.timeout_seconds", 30, 1800, errors)
    _check_command(search.get("command"), "web_search.command", errors)
    ranking = doc.get("ranking")
    if not isinstance(ranking, dict):
        errors.append("ranking must be an object")
        ranking = {}
    if not isinstance(ranking.get("enabled"), bool):
        errors.append("ranking.enabled must be true or false")
    _int(ranking.get("min_fit_score"), "ranking.min_fit_score", 0, 100, errors)
    _int(ranking.get("max_per_run"), "ranking.max_per_run", 0, 100, errors)
    _int(ranking.get("timeout_seconds"), "ranking.timeout_seconds", 10, 900, errors)
    _check_command(ranking.get("command"), "ranking.command", errors)
    notion = doc.get("notion")
    if not isinstance(notion, dict) or not all(isinstance(notion.get(k), bool) for k in ("enabled", "include_failed")):
        errors.append("notion.enabled and notion.include_failed must be true or false")
    tailoring = doc.get("tailoring")
    if not isinstance(tailoring, dict):
        errors.append("tailoring must be an object")
        tailoring = {}
    if not isinstance(tailoring.get("enabled"), bool):
        errors.append("tailoring.enabled must be true or false")
    _int(tailoring.get("timeout_seconds"), "tailoring.timeout_seconds", 10, 900, errors)
    _check_command(tailoring.get("command"), "tailoring.command", errors)
    worker = doc.get("worker")
    if not isinstance(worker, dict) or set(worker) - {"poll_minutes", "pipeline_every_hours", "max_memory_mb"}:
        errors.append("worker may set only poll_minutes, pipeline_every_hours and max_memory_mb")
        worker = {}
    _int(worker.get("poll_minutes"), "worker.poll_minutes", 5, 240, errors)
    _int(worker.get("pipeline_every_hours"), "worker.pipeline_every_hours", 1, 168, errors)
    _int(worker.get("max_memory_mb"), "worker.max_memory_mb", 64, 2048, errors)
    for check, key in ((outreach.validate_settings, "outreach"), (alerts.validate_settings, "alerts")):
        try:
            check(doc.get(key))
        except ValueError as exc:
            errors.append(str(exc))
    if errors:
        raise ValueError("; ".join(errors))
    return doc


def _merge(base: dict, extra: dict) -> dict:
    """extra over base; nested objects merge, lists and values replace."""
    out = json.loads(json.dumps(base))
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict) and key != "portals":
            out[key] = _merge(out[key], value)
        elif key == "portals" and isinstance(value, dict) and isinstance(out.get(key), dict):
            # Each portal merges over its defaults, so {"enabled": false} keeps its searches.
            for name, cfg in value.items():
                base_cfg = out[key].get(name)
                out[key][name] = {**base_cfg, **cfg} if isinstance(base_cfg, dict) and isinstance(cfg, dict) else cfg
        else:
            out[key] = value
    return out


def load_settings(path: Path) -> dict:
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ValueError(f"no settings at {path}; run `python3 tools/pipeline.py init`") from None
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read {path}: {exc}") from exc
    if not isinstance(doc, dict):
        raise ValueError(f"{path} must hold a JSON object")
    return validate_settings(_merge(DEFAULT_SETTINGS, doc))


# --------------------------------------------------------------------------- sources

def portal_argv(portals: Path, name: str, command: str, search: dict, query=None, jobage=None, limit=None,
                target=None) -> list:
    argv = ["bun", "run", str(portals / name / "cli" / "src" / "cli.ts"), command]
    if command == "detail":
        return argv + [target, "--format", "json"]
    if query:
        argv += ["--query", query]
    for key, value in search.items():
        if key in VALUE_FLAGS:
            argv += [VALUE_FLAGS[key], value]
        elif key in BOOL_FLAGS and value:
            argv.append(BOOL_FLAGS[key])
    if jobage:
        argv += ["--jobage", str(jobage)]
    if limit:
        argv += ["--limit", str(limit)]
    return argv + ["--format", "json"]


def run_portal(argv: list, timeout: float) -> tuple[int, str, str]:
    try:
        done = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", timeout=timeout,
                              cwd=str(ROOT))
    except subprocess.TimeoutExpired:
        return 1, "", f"timed out after {timeout:.0f} s"
    except OSError as exc:
        return 1, "", str(exc)
    return done.returncode, done.stdout, done.stderr


def _error_text(stderr: str) -> str:
    try:
        return str(json.loads(stderr).get("error"))[:300]
    except (json.JSONDecodeError, AttributeError):
        return (stderr or "no output").strip()[:300]


def _employment(value) -> str | None:
    for name, pattern in EMPLOYMENT:
        if isinstance(value, str) and re.search(pattern, value, re.I):
            return name
    return None


def _iso_day(value) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        return None


def _portal_hits(paths, settings, which, runner, errors) -> list:
    hits = []
    queries = settings["queries"] or [None]
    for name, cfg in settings["portals"].items():
        if not cfg["enabled"]:
            continue
        if not (paths.portals / name / "cli" / "src" / "cli.ts").is_file():
            errors.append({"source": name, "error": f"portal not installed in {paths.portals}"})
            continue
        if not which("bun"):
            errors.append({"source": name, "error": "bun is not installed, so portal CLIs can't run"})
            continue
        for search in cfg["searches"]:
            for query in queries:
                argv = portal_argv(paths.portals, name, "search", search, query=query,
                                   jobage=settings["jobage_days"], limit=settings["limit_per_search"])
                code, out, err = runner(argv, PORTAL_TIMEOUT)
                if code != 0:
                    errors.append({"source": name, "error": _error_text(err)})
                    continue
                try:
                    results = json.loads(out).get("results") or []
                except (json.JSONDecodeError, AttributeError):
                    errors.append({"source": name, "error": "search output is not the portal JSON shape"})
                    continue
                for hit in results:
                    if isinstance(hit, dict) and hit.get("title") and hit.get("url"):
                        hits.append({**hit, "portal": name, "source": "cli"})
    return hits


def _feed_hits(paths, settings, feeds_search, today, errors) -> list:
    if not settings["company_feeds"]["enabled"] or not paths.watchlist.exists():
        return []
    try:
        entries = company_feeds.load_watchlist(paths.watchlist)
    except ValueError as exc:
        errors.append({"source": "company-feeds", "error": str(exc)})
        return []
    if not entries:
        return []
    results, skipped = feeds_search(entries, company_feeds.Fetcher(), query=settings["queries"] or None,
                                    jobage=settings["jobage_days"], today=today)
    errors.extend({"source": "company-feeds", "error": f"{s['company']}: {s['error']}"} for s in skipped)
    return [{**r, "portal": "company-feeds", "source": "cli"} for r in results]


def _search_hits(paths, settings, which, search_model, errors) -> tuple[list, dict | None]:
    """Claude Code's web search: (hits, a summary for last_run.json), or ([], None) when it's off."""
    cfg = settings["web_search"]
    if not cfg["enabled"]:
        return [], None
    if not which(cfg["command"][0]):
        errors.append({"source": web_search.PORTAL, "error": f"{cfg['command'][0]} is not installed"})
        return [], {"found": 0, "dropped": 0}
    try:
        filters = job_filters.load_config(paths.filters)
    except ValueError as exc:  # a broken filters file also stops the store; say why here too
        errors.append({"source": web_search.PORTAL, "error": f"job_filters.json: {exc}"})
        return [], {"found": 0, "dropped": 0}
    text = web_search.prompt(settings["queries"], filters, settings["jobage_days"], cfg["max_results"])
    try:
        hits, dropped = web_search.parse(search_model(text, settings), cfg["max_results"])
    except (RuntimeError, ValueError) as exc:
        errors.append({"source": web_search.PORTAL, "error": str(exc)[:300]})
        return [], {"found": 0, "dropped": 0}
    return hits, {"found": len(hits), "dropped": dropped}


def _band(score, bands) -> str:
    if score is None:
        return "medium"  # nothing to compare: neither a strong nor a weak match
    return "high" if score >= bands["high"] else "medium" if score >= bands["medium"] else "low"


def _entry(hit: dict, today: date, profile, bands) -> dict:
    entry = {
        "title": hit["title"], "company": hit.get("company"), "url": hit["url"], "location": hit.get("location"),
        "first_seen": today.isoformat(), "posted_date": _iso_day(hit.get("date")),
        "deadline": _iso_day(hit.get("applicationDeadline")),
        "employment_type": hit.get("employment_type") or _employment(hit.get("employmentType")),
        "salary": hit.get("salary"), "workplace_type": hit.get("workplace_type"),
        "description": hit.get("description"), "status": "expired" if hit.get("isActive") is False else "new",
        "portal": hit["portal"], "source": hit["source"],
    }
    score = fit_score.baseline(entry, profile)["fit_score"] if profile else None
    entry["fit"] = _band(score, bands)
    return entry


# --------------------------------------------------------------------------- the run

WINDOWS_LOCK_OFFSET = 1 << 20  # a byte no pid reaches; Windows lets a lock sit past the end of a file


class RunLock:
    """An OS lock on a file, held for the whole run and freed by the OS if the run dies.

    `notion_store.py sync`, which can write decisions into seen_jobs.json, takes it too, so a
    sync started by hand and a run never overwrite each other's changes.
    """

    def __init__(self, path: Path):
        self.path = path
        self._fh = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = open(self.path, "a+", encoding="utf-8")
        try:
            if os.name == "nt":
                # Windows locks are mandatory byte ranges, so lock one byte far past the pid we
                # write below: locking where the file pointer happens to be ("a+" opens at the end)
                # made our own truncate and write fail with "Permission denied".
                import msvcrt
                self._fh.seek(WINDOWS_LOCK_OFFSET)
                msvcrt.locking(self._fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self._fh.close()
            raise Busy(f"another run is already running (lock: {self.path})") from None
        try:
            self._fh.seek(0)
            self._fh.truncate()
            self._fh.write(str(os.getpid()))
            self._fh.flush()
        except OSError:
            self._fh.close()
            raise
        return self

    def __exit__(self, *exc):
        self._fh.close()  # closing frees the lock; the file stays for the next run


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _store(paths: Paths, entries: list) -> dict:
    """Store entries through `scrape_state.py store` and return its JSON report."""
    with tempfile.TemporaryDirectory() as tmp:
        results = Path(tmp) / "jobs.json"
        results.write_text(json.dumps(entries, ensure_ascii=False), encoding="utf-8")
        args = argparse.Namespace(command="store", results=results, state=paths.state, tracker=paths.tracker,
                                  filters=paths.filters, set=[], fit_profile=paths.fit_profile)
        report = io.StringIO()
        with contextlib.redirect_stdout(report):
            code = scrape_state.run(args)
    if code != 0:
        raise RuntimeError("scrape_state store failed")
    return json.loads(report.getvalue())


MANUAL_FIELDS = {"title": 300, "company": 200, "url": 2000, "location": 200, "salary": 200, "description": 20000}


def store_lead(paths: Paths, lead: dict, today: date | None = None) -> dict:
    """Store one posting the user found themselves, the way a run stores a hit: filters, fit score, dedupe.

    For the dashboard's Add a lead. The caller holds RunLock. Raises ValueError for a bad lead.
    Returns scrape_state's report ("added" is empty when the posting was already known).
    """
    if not isinstance(lead, dict):
        raise ValueError("a lead must be an object")
    hit = {}
    for field, limit in MANUAL_FIELDS.items():
        value = lead.get(field)
        if value is None or value == "":
            continue
        if not isinstance(value, str) or len(value) > limit:
            raise ValueError(f"{field} must be text of at most {limit} characters")
        hit[field] = value.strip()
    if not hit.get("title"):
        raise ValueError("a lead needs a title")
    if not hit.get("url"):
        raise ValueError("a lead needs the link to its posting")
    if not hit.get("company"):
        # Leads are told apart by company and role, so two "ML intern" posts with no company would be one.
        raise ValueError("a lead needs its company")
    try:
        settings = load_settings(paths.settings)
    except ValueError:
        settings = _merge(DEFAULT_SETTINGS, {})  # fit bands for a lead don't wait on a settings file
    try:
        profile = fit_score.profile_if_present(paths.fit_profile)
    except ValueError:
        profile = None
    entry = _entry({**hit, "portal": "manual", "source": "manual"}, today or date.today(), profile,
                   settings["fit_bands"])
    try:
        return _store(paths, [entry])
    except ValueError as exc:  # scrape_state names what's wrong, such as a link that isn't http(s)
        raise ValueError(str(exc).removeprefix("job 1: ")) from None


def ask_claude(prompt: str, settings: dict, step: str = "reading") -> str:
    """Claude Code's answer to one prompt for `step` (a key of CLAUDE_STEPS), with that step's
    command and timeout and the tools the code allows it. Raises RuntimeError on failure."""
    cfg = settings[step]
    with tempfile.TemporaryDirectory() as empty:
        # An empty working folder: no project instructions, settings or files to reach.
        try:
            done = subprocess.run(cfg["command"] + CLAUDE_STEPS[step], input=prompt, capture_output=True,
                                  text=True,
                                  encoding="utf-8", timeout=cfg["timeout_seconds"], cwd=empty)
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"no answer within {cfg['timeout_seconds']} s") from None
        except OSError as exc:
            raise RuntimeError(f"could not start {cfg['command'][0]}: {exc}") from None
    if done.returncode != 0:
        # Newer Claude Code warns about a denied tool it no longer has (MultiEdit); that line is
        # kept in the list for older versions, and is never the reason a call failed.
        text = "\n".join(part for part in (done.stderr or done.stdout or "").splitlines()
                         if "matches no known tool" not in part).strip()
        raise RuntimeError((text or f"exit {done.returncode}")[:300])
    return done.stdout


def _read(paths, settings, profile, added, descriptions, ask_model) -> tuple[int, list]:
    reading = settings["reading"]
    if not reading["enabled"] or not added or not reading["max_per_run"]:
        return 0, []
    if not profile:
        return 0, [{"error": "reading needs fit_profile.json; run `python3 tools/fit_score.py init`"}]
    doc, seen = load_state(paths.state)
    done, errors = 0, []
    for key in added:
        entry = seen.get(key)
        if done >= reading["max_per_run"]:
            break
        if (not isinstance(entry, dict) or entry.get("filter_verdict") not in ("pass", "review")
                or not descriptions.get(key)):
            continue
        if entry.get("fit_score") is not None and entry["fit_score"] < reading["min_fit_score"]:
            continue
        try:
            answer = ask_model(fit_score.reading_prompt(entry.get("title"), descriptions[key]), settings)
            fit_score.apply_reading(entry, fit_score.parse_reading(answer), profile)
            entry["fit"] = _band(entry.get("fit_score"), settings["fit_bands"])
            done += 1
        except (RuntimeError, ValueError) as exc:
            errors.append({"key": key, "error": str(exc)[:300]})
    if done:
        save_state(paths.state, doc)
    return done, errors


def _rank(paths, settings, profile, added, descriptions, rank_model, today) -> tuple[int, list]:
    """Claude scores this run's new jobs that passed your filters; rank_state.py stores the scores."""
    cfg = settings["ranking"]
    if not cfg["enabled"] or not added or not cfg["max_per_run"]:
        return 0, []
    try:
        filters = job_filters.load_config(paths.filters)
    except ValueError as exc:
        return 0, [{"error": f"job_filters.json: {exc}"}]
    _, seen = load_state(paths.state)
    picked = []
    for key in added:
        entry = seen.get(key)
        if (not isinstance(entry, dict) or entry.get("filter_verdict") not in ("pass", "review")
                or entry.get("status") != "new" or not descriptions.get(key)):
            continue
        score = entry.get("fit_score")
        if score is not None and score < cfg["min_fit_score"]:
            continue
        picked.append((key, entry))
    # The keyword match is the first sort: the best of it is ranked first when a run has more than max_per_run.
    picked.sort(key=lambda item: -(item[1].get("fit_score") if item[1].get("fit_score") is not None else -1))
    rubric = auto_rank.rubric_text(paths.rubric)
    results, errors = [], []
    for key, entry in picked[:cfg["max_per_run"]]:
        try:
            answer = rank_model(auto_rank.prompt(entry.get("title"), entry.get("company"), descriptions[key],
                                                 rubric, profile, filters), settings)
            results.append(auto_rank.parse(answer, key))
        except (RuntimeError, ValueError) as exc:
            errors.append({"key": key, "error": str(exc)[:300]})
    if not results:
        return 0, errors
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "results.json"
        path.write_text(json.dumps(results), encoding="utf-8")
        # /rank's own write-back, so a job ranked here is stored exactly as /rank stores it.
        try:
            done = subprocess.run([sys.executable, str(RANK_STATE), "apply",
                                   "--results", str(path), "--state", str(paths.state), "--tracker",
                                   str(paths.tracker), "--today", today.isoformat()],
                                  capture_output=True, text=True, encoding="utf-8", timeout=120)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return 0, errors + [{"error": f"rank_state.py apply didn't finish: {exc}"}]
    try:
        report = json.loads(done.stdout)
    except json.JSONDecodeError:
        return 0, errors + [{"error": f"rank_state.py apply failed: {(done.stderr or done.stdout).strip()[:300]}"}]
    errors += [{"key": e.get("key"), "error": e.get("error")} for e in report.get("errors") or []]
    return len(report.get("ranked") or []) + len(report.get("vetoed") or []), errors


def _notion(paths: Paths, settings: dict, make_store) -> dict:
    if not settings["notion"]["enabled"]:
        return {"enabled": False}
    try:
        store = make_store(paths, settings)
        if store is None:
            return {"enabled": True, "error": f"no Notion token: {notion_store.TOKEN_HELP}"}
        return {"enabled": True, **store.sync()}
    except (ValueError, notion_store.NotionError, OSError) as exc:
        return {"enabled": True, "error": str(exc)[:300]}


def make_notion_store(paths: Paths, settings: dict):
    token = notion_store.find_token()
    if not token:
        return None
    return notion_store.NotionStore(notion_store.NotionApi(token), state=paths.state,
                                    sync_state=paths.state.parent / "notion_store.json",
                                    include_failed=settings["notion"]["include_failed"])


def _alerts(paths: Paths, settings: dict, today: date, opener=None) -> dict:
    """Strong matches since the last run, to the dashboard and (with ntfy_url) your phone."""
    if not settings["alerts"]["enabled"] or not paths.state.exists():
        return {"alerted": 0, "sent": False}
    try:
        return alerts.run(load_state(paths.state)[1], settings["alerts"], path=paths.state.parent / "alerts.json",
                          today=today, opener=opener)
    except (OSError, ValueError) as exc:
        return {"alerted": 0, "sent": False, "error": str(exc)[:300]}


def run(paths: Paths, today=None, dry_run=False, run_portal=run_portal, feeds_search=company_feeds.search,
        ask_model=ask_claude, which=shutil.which, make_store=make_notion_store, search_model=None,
        rank_model=None, alert_opener=None) -> dict:
    """One whole run. Returns the summary also written to last_run.json."""
    search_model = search_model or functools.partial(ask_claude, step="web_search")
    rank_model = rank_model or functools.partial(ask_claude, step="ranking")
    today = today or date.today()
    settings = load_settings(paths.settings)
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with RunLock(paths.lock):
        errors: list = []
        try:
            profile = fit_score.profile_if_present(paths.fit_profile)
        except ValueError as exc:  # a broken profile costs the fit bands, not the run
            errors.append({"source": "fit_profile.json", "error": str(exc)})
            profile = None
        hits = _feed_hits(paths, settings, feeds_search, today, errors)
        hits += _portal_hits(paths, settings, which, run_portal, errors)
        found, searched = _search_hits(paths, settings, which, search_model, errors)
        hits += found
        seen = load_state(paths.state)[1] if paths.state.exists() else {}
        selected, counts = scrape_state.select(hits, seen, tracker_pairs(paths.tracker), strict=False)
        details, ready, waiting = 0, [], 0
        for hit in selected:
            if hit["portal"] == "company-feeds" or hit.get("description"):
                ready.append(hit)
                continue
            if details >= settings["max_details_per_run"]:
                waiting += 1  # left unstored, so a later run fetches its detail
                continue
            target = str(hit.get("id") or hit["url"])
            if target.startswith("-") or len(target) > 500:
                # A portal's id is its data, never a flag for its own CLI.
                errors.append({"source": hit["portal"],
                               "error": f"skipped a result with an unusable id {target[:60]!r}"})
                continue
            details += 1
            code, out, err = run_portal(portal_argv(paths.portals, hit["portal"], "detail", {}, target=target),
                                        PORTAL_TIMEOUT)
            if code != 0:
                if "JOB_CLOSED" in err:
                    hit["isActive"] = False  # stored as expired, so it is never fetched again
                    ready.append(hit)
                else:
                    errors.append({"source": hit["portal"], "error": f"detail failed: {_error_text(err)}"})
                continue
            try:
                detail = json.loads(out)
            except json.JSONDecodeError:
                detail = None
            if not isinstance(detail, dict):
                errors.append({"source": hit["portal"], "error": "detail output is not a JSON object"})
                continue
            hit.update({k: v for k, v in detail.items() if v is not None and k not in ("title", "url", "company")})
            ready.append(hit)
        entries = [_entry(hit, today, profile, settings["fit_bands"]) for hit in ready]
        summary = {"ok": True, "dry_run": dry_run, "started": started, "candidates": len(entries),
                   "already_seen": counts["already_seen"], "already_applied": counts["already_applied"],
                   "invalid": len(counts["invalid"]), "details_fetched": details, "waiting_for_detail": waiting,
                   "added": 0, "verdicts": {}, "read": 0, "ranked": 0,
                   "source_errors": errors, "reading_errors": [], "ranking_errors": []}
        if searched is not None:
            summary["web_search"] = searched
        if not dry_run and entries:
            descriptions = {make_key(e.get("company"), e["title"], e["url"]): e.get("description") for e in entries}
            stored = _store(paths, entries)
            summary["added"] = len(stored["added"])
            summary["verdicts"] = stored["filters"]
            summary["read"], summary["reading_errors"] = _read(paths, settings, profile, stored["added"],
                                                               descriptions, ask_model)
            summary["ranked"], summary["ranking_errors"] = _rank(paths, settings, profile, stored["added"],
                                                                 descriptions, rank_model, today)
        if not dry_run:
            # After the store, readings and ranking, so the rows carry this run's scores.
            summary["notion"] = _notion(paths, settings, make_store)
            summary["alerts"] = _alerts(paths, settings, today, alert_opener)
        summary["finished"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        if not dry_run:
            _write_json(paths.last_run, summary)
    return summary


# --------------------------------------------------------------------------- CLI

LAUNCHD_LABEL = "com.ai-job-search.pipeline"


def schedule_text(hours: int) -> str:
    from shlex import quote as q
    from xml.sax.saxutils import escape as x
    python, root = sys.executable or "python3", str(ROOT)
    log = f"{root}/job_scraper/pipeline.log"
    return f"""Nothing is installed for you. Pick one:

cron (Linux, or macOS): run `crontab -e` and add this line:

0 */{hours} * * * cd {q(root)} && {q(python)} tools/pipeline.py run >> {q(log)} 2>&1

launchd (macOS): save this as ~/Library/LaunchAgents/{LAUNCHD_LABEL}.plist, then run
`launchctl load ~/Library/LaunchAgents/{LAUNCHD_LABEL}.plist`:

<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>{LAUNCHD_LABEL}</string>
  <key>ProgramArguments</key>
  <array><string>{x(python)}</string><string>tools/pipeline.py</string><string>run</string></array>
  <key>WorkingDirectory</key><string>{x(root)}</string>
  <key>StartInterval</key><integer>{hours * 3600}</integer>
  <key>StandardOutPath</key><string>{x(log)}</string>
  <key>StandardErrorPath</key><string>{x(log)}</string>
</dict>
</plist>

A run only happens while the laptop is awake; launchd catches up once after a sleep.
"""


def _force_utf8_output() -> None:
    """Write UTF-8 whatever the host's default encoding is (see robots_check.py)."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)  # absent on a StringIO under test
        if reconfigure:
            reconfigure(encoding="utf-8")


def main(argv=None) -> int:
    _force_utf8_output()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init", help="copy pipeline_settings.example.json to pipeline_settings.json")
    r = sub.add_parser("run", help="one whole run")
    r.add_argument("--dry-run", action="store_true", help="find and deduplicate, but store nothing")
    sub.add_parser("check", help="validate the settings and say which tools are available")
    s = sub.add_parser("schedule", help="print a cron line and a launchd plist for a regular run")
    s.add_argument("--every-hours", type=int, default=6, choices=(1, 2, 3, 4, 6, 8, 12, 24),
                   help="a divisor of 24, so the runs stay evenly spaced across midnight")
    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            if SETTINGS.exists():
                raise ValueError(f"{SETTINGS.name} already exists; edit it instead")
            shutil.copyfile(EXAMPLE, SETTINGS)
            print(f"Created {SETTINGS.name}. Add your search terms under queries; PIPELINE.md explains the rest.")
            return 0
        if args.command == "schedule":
            print(schedule_text(args.every_hours))
            return 0
        if args.command == "check":
            settings = load_settings(SETTINGS)
            report = {"settings": "ok", "bun": bool(shutil.which("bun")),
                      "claude": bool(shutil.which(settings["reading"]["command"][0])),
                      "watchlist": company_feeds.WATCHLIST.exists(), "fit_profile": fit_score.PROFILE.exists()}
            print(json.dumps(report))
            return 0
        print(json.dumps(run(Paths(), dry_run=args.dry_run), ensure_ascii=False, indent=2))
        return 0
    except Busy as exc:
        print(f"pipeline: {exc}", file=sys.stderr)
        return 0  # an overlapping scheduled run is not a failure
    except (ValueError, RuntimeError, OSError) as exc:
        print(f"pipeline: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
