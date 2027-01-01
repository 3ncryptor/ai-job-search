#!/usr/bin/env python3
"""A local, interactive dashboard for the job search: one command, no installs.

    python3 tools/dashboard.py                    # then open http://127.0.0.1:8765
    python3 tools/dashboard.py --open             # and open it in your browser
    python3 tools/dashboard.py --source notion    # jobs from your Notion database

What you can do in it:
  Leads         browse what /scrape found (job_scraper/seen_jobs.json) with
                your filters' verdicts, shortlist or skip each one, and add a
                lead you found yourself (a post's link and text)
  Applications  read your job_search_tracker.csv
  Drafts        read tailored CVs, cover letters and email drafts, and mark
                each approved or rejected
  Filters       change your job_filters.json and re-apply it to stored leads
  Search        change pipeline_settings.json: search terms, sources (LinkedIn
                on or off), fit bands, the Claude reading and the Notion sync
  Skills        change fit_profile.json and score stored leads again
  Companies     change job_watchlist.json, the boards the company feeds read
  Outreach      your cold emails, their follow-ups and referral asks
                (job_scraper/outreach.json): copy a draft into your own mail app,
                then mark it sent or replied

On a lead you can also build its one-page CV from your persona
(tools/persona_cv.py), and once you've looked it over, Apply: that records the
lead in job_search_tracker.csv as drafted and opens the posting, where you
submit it yourself (tools/applications.py). Applied marks it submitted.

Everything stays on this computer. The server listens on 127.0.0.1 only, never
sends email and never submits an application. Its only network requests are to
api.notion.com, and only with --source notion (see NOTION_STORE.md): the jobs are
read from your Notion database, joined with seen_jobs.json, which stays the copy
used when Notion is out of reach. The Notion token stays in the server. A
shortlist, skip or approve is a mark in a local file, nothing more:
  shortlist / skip   `user_decision` on the entry in seen_jobs.json, and with
                     --source notion its row's Decision too
                     (/rank ranks shortlisted jobs first and leaves skipped ones out)
  approve / reject   job_scraper/review_marks.json (gitignored)
  build CV           cv/persona/<company>_<role>/ (gitignored)
  apply / applied    a row in job_search_tracker.csv, as /apply and /outcome write it
  outreach           job_scraper/outreach.json (gitignored)

Stdlib only (http.server). Static files are in tools/dashboard/.
"""

import argparse
import contextlib
import csv
import functools
import hashlib
import json
import os
import re
import secrets
import sys
import tempfile
import threading
import time
import webbrowser
from datetime import date, datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import alerts  # noqa: E402
import applications  # noqa: E402
import company_feeds  # noqa: E402
import fit_score  # noqa: E402
import job_filters  # noqa: E402
import notion_store  # noqa: E402
import outreach  # noqa: E402
import outreach_draft  # noqa: E402
import persona as persona_mod  # noqa: E402
import persona_cv  # noqa: E402
import project_memory  # noqa: E402
import pipeline  # noqa: E402
import reply_odds  # noqa: E402
from rank_state import norm, save_state  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
STATIC = Path(__file__).resolve().parent / "dashboard"
DEFAULT_PORT = 8765
MAX_BODY = 256 * 1024
DECISIONS = ("shortlist", "skip")
SOURCES = ("local", "notion")
NOTION_CACHE_SECONDS = 30  # the page reloads on focus; Notion allows about three requests a second
NOTION_MIN_GAP = 5  # seconds between two reads, even when the page asks for fresh data
NOTION_TIMEOUT = 8  # one try, so a slow Notion never holds the page, or the lock a decision takes
# What a Notion row decides for a lead; the rest (filter notes, pay facts, strengths) is only local.
NOTION_FIELDS = ("title", "company", "url", "location", "status", "fit", "fit_score", "fit_basis", "fit_matched",
                 "fit_missing", "rank_score", "rank_verdict", "deadline", "posted_date", "first_seen",
                 "filter_verdict", "remote_label", "user_decision", "portal", "salary",
                 "request", "request_status", "request_result", "cv_file")
MARKS = ("approved", "rejected")
TRACKER_FIELDS = ["date", "company", "sector", "role", "role_type", "channel", "status", "contact_person",
                  "fit_rating", "notes", "cv_file", "cover_letter_file", "source", "deadline"]

# The only files the Drafts view may list or serve, relative to the repo root.
# The stock examples are templates, not drafts, so they are left out.
DRAFT_PATTERNS = (
    ("cv", re.compile(r"^cv/main_(?!example\.)[\w.\-]+\.(pdf|tex|typ|md|txt)$")),
    ("cover_letter", re.compile(r"^cover_letters/[cC]over_(?!example\.)[\w.\-]+\.(pdf|tex|typ|md|txt)$")),
    ("email", re.compile(r"^drafts/emails/[\w.\-]+\.(md|txt|eml)$")),
    # One-page CVs from tools/persona_cv.py, one folder per lead.
    ("persona_cv", re.compile(r"^cv/persona/\w+/cv\.(pdf|html)$")),  # folder_name keeps any letter
)
CONTENT_TYPES = {".pdf": "application/pdf", ".tex": "text/plain; charset=utf-8", ".typ": "text/plain; charset=utf-8",
                 ".md": "text/plain; charset=utf-8", ".txt": "text/plain; charset=utf-8",
                 ".eml": "text/plain; charset=utf-8", ".html": "text/html; charset=utf-8"}
STATIC_FILES = {"/": ("index.html", "text/html; charset=utf-8"),
                "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                "/app.css": ("app.css", "text/css; charset=utf-8"),
                # Installable as an app (a PWA): its manifest, icons and service worker.
                "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
                "/sw.js": ("sw.js", "text/javascript; charset=utf-8"),
                "/icon.svg": ("icon.svg", "image/svg+xml"),
                "/icon-192.png": ("icon-192.png", "image/png"),
                "/icon-512.png": ("icon-512.png", "image/png"),
                "/icon-maskable-512.png": ("icon-maskable-512.png", "image/png")}
PAGE_CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; "
            "manifest-src 'self'; worker-src 'self'; frame-src 'self'; base-uri 'none'; form-action 'none'; "
            "frame-ancestors 'none'")
HOST_NAME = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$")
# Draft files open only inside the dashboard. Text is also sandboxed; a PDF is
# not, because browsers refuse to render a PDF in a sandboxed frame.
FILE_CSP = "default-src 'none'; frame-ancestors 'self'"
TEXT_CSP = FILE_CSP + "; sandbox"
# A CV page carries its own styles and nothing else: no scripts, no requests, sandboxed.
CV_HTML_CSP = "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'self'; sandbox"
OUTREACH_STATUSES = ("sent", "replied", "closed")


class Busy(Exception):
    """A pipeline run or a Notion sync is changing seen_jobs.json right now."""


def project_memory_summary(project: dict) -> str:
    return persona_cv.project_description(project)


class Workspace:
    """The files the dashboard reads and writes, rooted at one repo checkout."""

    def __init__(self, root: Path, source: str = "local", make_store=None):
        if source not in SOURCES:
            raise ValueError(f"source must be one of {SOURCES}")
        self.root = root.resolve()
        self.state = self.root / "job_scraper" / "seen_jobs.json"
        self.tracker = self.root / "job_search_tracker.csv"
        self.filters = self.root / "job_filters.json"
        self.marks = self.root / "job_scraper" / "review_marks.json"
        self.pipeline_settings = self.root / "pipeline_settings.json"
        self.fit_profile = self.root / "fit_profile.json"
        self.watchlist = self.root / "job_watchlist.json"
        self.run_lock = self.root / "job_scraper" / "pipeline.lock"
        self.persona = self.root / "persona.json"
        self.memory = self.root / project_memory.STORE.name
        self.cv_base = self.root / "cv" / "persona"
        self.outreach = self.root / "job_scraper" / "outreach.json"
        self.alerts = self.root / "job_scraper" / "alerts.json"
        self.lock = threading.Lock()
        self.cv_lock = threading.Lock()  # one CV build at a time, without holding up the other writes
        self.draft_lock = threading.Lock()  # one Claude outreach draft at a time, the same way
        self.source = source
        self._make_store = make_store or self._notion_store
        self._notion = (None, None, None)  # (read at, jobs by key, error)
        self._notion_lock = threading.Lock()
        self._notion_generation = 0  # moves on each write, so a read started before it isn't kept

    def _notion_store(self):
        token = notion_store.find_token(self.root / ".env")
        if not token:
            raise ValueError(f"no Notion token: {notion_store.TOKEN_HELP}")
        api = notion_store.NotionApi(token, timeout=NOTION_TIMEOUT, attempts=1)
        return notion_store.NotionStore(api, state=self.state,
                                        sync_state=self.root / "job_scraper" / "notion_store.json")

    @contextlib.contextmanager
    def _writing_jobs(self):
        """Both locks: this server's threads, and the one a pipeline run or a Notion sync holds."""
        with self.lock:
            try:
                with pipeline.RunLock(self.run_lock):
                    yield
            except pipeline.Busy:
                raise Busy("a scheduled run or a Notion sync is updating your jobs; try again in a minute") from None

    def notion_jobs(self, fresh: bool = False) -> tuple[dict | None, str | None]:
        """The jobs as Notion has them, by key, or (None, why not). Kept for a short while."""
        with self._notion_lock:
            read_at, jobs, error = self._notion
            generation = self._notion_generation
        if read_at is not None:
            age = time.monotonic() - read_at
            if age < NOTION_MIN_GAP or (not fresh and age < NOTION_CACHE_SECONDS):
                return jobs, error
        try:
            jobs, error = self._make_store().view(), None
        except (ValueError, notion_store.NotionError, OSError) as exc:
            jobs, error = None, str(exc)[:300]
        with self._notion_lock:
            if generation == self._notion_generation:
                self._notion = (time.monotonic(), jobs, error)
        return jobs, error

    def _forget_notion(self) -> None:
        with self._notion_lock:
            self._notion = (None, None, None)
            self._notion_generation += 1

    # -- reading
    def _load_seen(self) -> tuple[dict, dict]:
        if not self.state.is_file():
            return {"seen": {}}, {}
        doc = json.loads(self.state.read_text(encoding="utf-8"))
        seen = doc.get("seen") if isinstance(doc, dict) and "seen" in doc else doc
        if not isinstance(seen, dict):
            raise ValueError("seen_jobs.json holds no job entries")
        return doc, seen

    def leads(self, notion: dict | None = None, applied: dict | None = None, odds: dict | None = None,
              bands: dict | None = None) -> list[dict]:
        """Every lead in seen_jobs.json; with `notion` (jobs by key), Notion's values win and
        rows only Notion has are added. `applied` maps (company, role) to its tracker status, and
        `odds` is reply_odds' model, for the lead's application and reply odds."""
        _, seen = self._load_seen()
        try:
            filters = job_filters.load_config(self.filters)
        except (OSError, ValueError):
            filters = None  # pay stays as posted; the Filters page names what's wrong
        bands = bands or pipeline.DEFAULT_SETTINGS["fit_bands"]
        out = {}
        for key, entry in seen.items():
            if not isinstance(entry, dict):
                continue
            facts = entry.get("filter_facts") if isinstance(entry.get("filter_facts"), dict) else {}
            out[key] = {
                "key": key,
                **{f: entry.get(f) for f in (
                    "title", "company", "url", "location", "status", "fit", "fit_score", "fit_basis",
                    "fit_matched", "fit_missing", "rank_score", "rank_verdict", "deadline", "posted_date",
                    "first_seen", "employment_type", "filter_verdict", "remote_label", "filter_reasons",
                    "strengths", "gaps", "user_decision", "portal", "salary")},
                "pay": facts.get("pay"),
                # The same pay in your filter's currency and period, so leads can be sorted by it.
                "pay_mine": job_filters.pay_in_my_terms(facts.get("pay"), filters) if filters else None,
                "role_type": facts.get("role_type"),
                "company_quality": job_filters.company_quality(
                    {**facts, "company": facts.get("company") or entry.get("company")}, filters)[0]
                if filters else None,
                "cv": self._cv_info(entry),
                "application": (applied or {}).get((norm(entry.get("company")), norm(entry.get("title")))),
                "reply_odds": reply_odds.odds_for(entry.get("rank_score") if isinstance(
                    entry.get("rank_score"), (int, float)) else entry.get("fit_score"), odds or {}, bands),
            }
        for key, job in (notion or {}).items():
            # A row only Notion has: decide it there, since there's no local entry to write.
            lead = out.setdefault(key, {"key": key, "pay": None, "pay_mine": None, "role_type": None,
                                        "only_in_notion": True})
            lead.update({f: job.get(f) for f in NOTION_FIELDS})
            lead["notion_url"] = job.get("page_url")
        return list(out.values())

    def _cv_info(self, entry: dict) -> dict | None:
        """The lead's built CV: its files (as /files/ paths), kind of role and match, or None."""
        try:
            folder = persona_cv.out_dir_for(entry, self.cv_base)
        except ValueError:
            return None
        record = folder / "cv.json"
        if not record.is_file():
            return None
        try:
            cv = json.loads(record.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(cv, dict):
            return None
        rel = folder.relative_to(self.root).as_posix()
        files = {ext: f"{rel}/cv.{ext}" for ext in ("pdf", "html") if (folder / f"cv.{ext}").is_file()}
        match = cv.get("match") if isinstance(cv.get("match"), dict) else {}
        tailoring = cv.get("tailoring") if isinstance(cv.get("tailoring"), dict) else {}
        def names(value) -> list:
            return [str(v) for v in value] if isinstance(value, list) else []
        projects = cv.get("projects") if isinstance(cv.get("projects"), list) else []
        layout = cv.get("layout") if isinstance(cv.get("layout"), dict) else {}
        return {"files": files, "archetype": cv.get("archetype"), "built": cv.get("built"),
                "projects": [str(p.get("name")) for p in projects if isinstance(p, dict)],
                "bullets": cv.get("bullets") if isinstance(cv.get("bullets"), int) else None,
                "covered": names(match.get("covered")), "missing": names(match.get("missing")),
                "tailored_by": tailoring.get("by"), "rejected": len(tailoring.get("rejected") or []),
                "layout_ok": layout.get("ok") if isinstance(layout.get("ok"), bool) else None,
                "layout_problems": applications.layout_problems(folder)[:6]}

    def applications(self) -> list[dict]:
        if not self.tracker.is_file():
            return []
        with self.tracker.open(encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.reader(fh))
        if not rows:
            return []
        header = [h.strip() for h in rows[0]]
        if "company" not in header:  # a headerless tracker: the documented column order
            header, body = TRACKER_FIELDS, rows
        else:
            body = rows[1:]
        return [{f: (row[i].strip() if i < len(row) else "") for i, f in enumerate(header) if f in TRACKER_FIELDS}
                for row in body if any(cell.strip() for cell in row)]

    def _read_marks(self) -> dict:
        if not self.marks.is_file():
            return {}
        data = json.loads(self.marks.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}

    def draft_kind(self, rel: str) -> str | None:
        for kind, pattern in DRAFT_PATTERNS:
            if pattern.match(rel):
                return kind
        return None

    def drafts(self) -> list[dict]:
        marks = self._read_marks()
        found = []
        for folder in ("cv", "cover_letters", "drafts/emails"):
            base = self.root / folder
            if not base.is_dir():
                continue
            for path in sorted(base.iterdir()):
                rel = path.relative_to(self.root).as_posix()
                kind = self.draft_kind(rel)
                if not kind or path.is_symlink() or not path.is_file():
                    continue
                stem = re.sub(r"^(main|cover|Cover)_", "", path.stem)
                found.append({
                    "path": rel, "kind": kind, "name": path.name, "group": stem,
                    "format": path.suffix.lstrip(".").lower(),
                    "modified": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).strftime("%Y-%m-%d"),
                    "mark": (marks.get(rel) or {}).get("mark"),
                })
        if self.cv_base.is_dir():
            for folder in sorted(self.cv_base.iterdir()):
                title = self._cv_title(folder)
                for name in ("cv.pdf", "cv.html"):
                    path = folder / name
                    rel = path.relative_to(self.root).as_posix() if path.is_file() else ""
                    if rel and self.draft_kind(rel) and not path.is_symlink():
                        found.append({
                            "path": rel, "kind": "persona_cv", "name": f"{folder.name} {name}", "group": folder.name,
                            "title": title,
                            "format": path.suffix.lstrip(".").lower(),
                            "modified": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).strftime(
                                "%Y-%m-%d"),
                            "mark": (marks.get(rel) or {}).get("mark"),
                        })
                        break  # the PDF when there is one, else the page
        return found

    @staticmethod
    def _cv_title(folder: Path) -> str | None:
        """"Company · Role" from a built CV's record, for the Drafts list; None if it can't be read."""
        try:
            job = json.loads((folder / "cv.json").read_text(encoding="utf-8")).get("job") or {}
        except (OSError, ValueError, AttributeError):
            return None
        parts = [str(job.get(k) or "").strip()[:120] for k in ("company", "title")] if isinstance(job, dict) else []
        return " · ".join(p for p in parts if p) or None

    def filters_view(self) -> dict:
        # A value the checks refuse still shows, so it can be fixed; an unreadable file can't be saved over.
        doc, broken = self._read_doc(self.filters)
        config = job_filters._deep_merge(job_filters.DEFAULTS, doc or {})
        errors = job_filters.validate(config) if not broken else []
        return {"file_exists": self.filters.is_file(), "config": config, "error": broken or "; ".join(errors) or None,
                "broken": bool(broken),
                "choices": {"role.types": list(job_filters.ROLE_TYPES), "company.stages": list(job_filters.STAGES),
                            "apply.methods": list(job_filters.APPLY_METHODS),
                            "workplace.allow": ["remote", "hybrid", "onsite"],
                            "review_when_unknown": list(job_filters.FILTER_NAMES),
                            "pay.period": list(job_filters.PERIODS), "region.mode": list(job_filters.REGION_MODES)}}

    @staticmethod
    def _read_doc(path: Path) -> tuple[dict | None, str | None]:
        """A settings file's JSON object, or (None, None) when there is none, or (None, why) when it is broken."""
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None, None
        except (OSError, ValueError) as exc:
            return None, f"cannot read {path.name}: {exc}"
        return (doc, None) if isinstance(doc, dict) else (None, f"{path.name} must hold a JSON object")

    def pipeline_view(self) -> dict:
        doc, broken = self._read_doc(self.pipeline_settings)
        config = pipeline._merge(pipeline.DEFAULT_SETTINGS, doc or {})
        error = broken
        if not broken:
            try:
                pipeline.validate_settings(config)
            except (ValueError, TypeError, AttributeError) as exc:
                error = str(exc)
        config.pop("_comment", None)
        return {"file_exists": self.pipeline_settings.is_file(), "config": config, "error": error,
                "broken": bool(broken)}

    def fit_profile_view(self) -> dict:
        doc, broken = self._read_doc(self.fit_profile)
        error = broken
        if doc is not None:
            try:
                fit_score.validate_profile(doc)
            except ValueError as exc:
                error = str(exc)
        given = doc or {}
        raw = given.get("skills") if isinstance(given.get("skills"), list) else []
        skills = [{"name": s.get("name", ""), "level": s.get("level", "working"), "aliases": s.get("aliases", [])}
                  for s in raw if isinstance(s, dict)]
        weights = given.get("weights") if isinstance(given.get("weights"), dict) else {}
        weights = {**fit_score.DEFAULT_WEIGHTS, **weights}
        return {"file_exists": self.fit_profile.is_file(), "config": {"skills": skills, "weights": weights},
                "error": error, "broken": bool(broken), "choices": {"skills.level": list(fit_score.LEVELS)}}

    def watchlist_view(self) -> dict:
        doc, broken = self._read_doc(self.watchlist)
        error = broken
        raw = (doc or {}).get("companies", [])
        if doc is not None:
            try:
                company_feeds.validate_entries(raw)
            except ValueError as exc:
                error = str(exc)
        companies = [c for c in raw if isinstance(c, dict)] if isinstance(raw, list) else []
        return {"file_exists": self.watchlist.is_file(), "config": {"companies": companies}, "error": error,
                "broken": bool(broken),
                "choices": {"companies.ats": list(company_feeds.ATS_NAMES),
                            "companies.region": list(company_feeds.LEVER_REGIONS)}}

    def _settings(self) -> dict:
        """The pipeline settings, or the defaults when the file is missing or broken."""
        try:
            return pipeline.load_settings(self.pipeline_settings)
        except ValueError:
            return pipeline._merge(pipeline.DEFAULT_SETTINGS, {})

    def persona_view(self) -> dict:
        if not self.persona.is_file():
            return {"exists": False}
        try:
            persona = persona_mod.load(self.persona)
        except ValueError as exc:
            return {"exists": True, "error": str(exc)[:500]}
        shown = [p for p in persona["projects"] if not p["hide"]]
        return {"exists": True, "name": persona["name"], "github_user": persona["rules"]["github_user"],
                "projects": len(shown), "with_highlights": sum(1 for p in shown if p["highlights"]),
                "hidden": len(persona["projects"]) - len(shown)}

    def projects_view(self) -> dict:
        """Your shown projects with their tier and review from the project memory, best tier first."""
        try:
            persona = persona_mod.load(self.persona) if self.persona.is_file() else None
            doc = project_memory.load(self.memory)
        except ValueError as exc:
            return {"items": [], "error": str(exc)[:300]}
        if persona is None:
            return {"items": []}
        items = []
        for project in persona["projects"]:
            if project["hide"] and not (doc["projects"].get(project["url"].lower().rstrip("/")) or {}).get("override"):
                continue
            entry = doc["projects"].get(project["url"].lower().rstrip("/")) or {}
            facts, review, first = entry.get("facts") or {}, entry.get("review") or {}, entry.get("first") or {}
            commits = facts.get("commits") or 0
            items.append({
                "name": project["name"], "url": project["url"], "tier": project_memory.tier_of(entry),
                "by": "you" if (entry.get("override") or {}).get("tier") else "claude" if review else
                      "facts" if first else None,
                "summary": review.get("summary") or project_memory_summary(project),
                "why": review.get("why") or "; ".join(first.get("why") or []),
                "complexity": review.get("complexity"), "quality": review.get("quality"),
                "ownership": review.get("ownership"), "roles": review.get("roles") or [],
                "strengths": review.get("strengths") or [], "weaknesses": review.get("weaknesses") or [],
                "bullets": review.get("bullets") or [], "reviewed": review.get("on"),
                "last_commit": facts.get("last_commit"), "first_commit": facts.get("first_commit"),
                "commits": commits, "mine": round(100 * (facts.get("my_commits") or 0) / commits) if commits else None,
                "tests": facts.get("tests"), "ci": facts.get("ci"), "tags": facts.get("tags"),
                "languages": facts.get("languages") or [], "highlights": len(project["highlights"])})
        rank = {t: i for i, t in enumerate(project_memory.PINS)}
        items.sort(key=lambda x: (rank.get(x["tier"], len(rank)), x["name"].lower()))
        return {"items": items}

    def set_project_tier(self, name, tier) -> dict:
        if not isinstance(name, str) or not isinstance(tier, str):
            raise ValueError("name and tier are required")
        with self.lock:
            doc = project_memory.load(self.memory)
            entry = project_memory.set_tier(doc, name, tier)
            project_memory.save(self.memory, doc)
        return {"name": entry["name"], "tier": project_memory.tier_of(entry)}

    def outreach_view(self, settings: dict, leads: list) -> dict:
        try:
            view = outreach.view(self.outreach, settings.get("outreach"))
            deadlines = {lead["key"]: lead.get("deadline") for lead in leads if lead.get("deadline")}
            view["due"] = outreach.due(self.outreach, settings.get("outreach"), deadlines=deadlines)
        except (ValueError, TypeError, AttributeError) as exc:  # a hand-edited outreach.json costs this view only
            return {"items": [], "due": {}, "error": f"{self.outreach.name} can't be read: {str(exc)[:300]}"}
        return view

    def alerts_view(self) -> list:
        return [a for a in alerts.load(self.alerts)["alerted"] if isinstance(a, dict)][-20:][::-1]

    @staticmethod
    def kpis(leads: list, apps: list, out: dict, odds: dict, today: date) -> dict:
        """The numbers across the top of the dashboard."""
        week = date.fromordinal(today.toordinal() - 7).isoformat()
        statuses = [str(a.get("status") or "").strip().lower().replace(" ", "_") for a in apps]
        submitted = [s for s in statuses if s and s not in ("drafted", "withdrawn")]
        due = out.get("due") or {}
        return {
            "leads": len(leads),
            "new_this_week": sum(1 for lead in leads if str(lead.get("first_seen") or "") >= week),
            "passing": sum(1 for lead in leads if lead.get("filter_verdict") == "pass"),
            "shortlisted": sum(1 for lead in leads if lead.get("user_decision") == "shortlist"),
            "cvs": sum(1 for lead in leads if lead.get("cv")),
            "drafted": statuses.count("drafted"),
            "applied": len(submitted),
            "interviews": sum(1 for s in statuses if s in ("interview", "offer", "hired", "offer_declined")),
            "reply_rate": odds.get("overall") if odds.get("ready") else None,
            "outreach_sent": sum(1 for i in out.get("items", []) if i.get("status") in ("sent", "replied")),
            "follow_ups_due": len(due.get("follow_ups") or []),
        }

    def snapshot(self, fresh: bool = False) -> dict:
        source = {"kind": self.source}
        notion = None
        if self.source == "notion":
            notion, error = self.notion_jobs(fresh)
            if error:
                source["error"] = error
        settings = self._settings()
        apps = self.applications()
        applied = {(norm(a.get("company")), norm(a.get("role"))): a.get("status") for a in apps}
        try:
            odds = reply_odds.model(apps, settings["fit_bands"])
        except (TypeError, ValueError):
            odds = {"ready": False}
        leads = self.leads(notion, applied, odds, settings["fit_bands"])
        out = self.outreach_view(settings, leads)
        today = date.today()
        return {"leads": leads, "applications": apps, "drafts": self.drafts(),
                "filters": self.filters_view(), "pipeline": self.pipeline_view(),
                "fit_profile": self.fit_profile_view(), "watchlist": self.watchlist_view(),
                "outreach": out, "alerts": self.alerts_view(), "persona": self.persona_view(),
                "projects": self.projects_view(),
                "reply_odds": odds, "kpis": self.kpis(leads, apps, out, odds, today),
                "source": source, "today": today.isoformat()}

    # -- CVs, applying and outreach (local files only; nothing is sent)
    def build_cv(self, key: str, claude: bool = False) -> dict:
        ask, settings = None, None
        if claude:
            settings = self._settings()
            if not settings["tailoring"]["enabled"]:
                raise ValueError("turn on Claude tailoring on the Search page first")
            ask = functools.partial(pipeline.ask_claude, step="tailoring")
        # A build only reads seen_jobs.json and writes its own folder, so the Claude call (up to
        # tailoring.timeout_seconds) never holds the lock that every other write waits on.
        if not self.cv_lock.acquire(blocking=False):
            raise Busy("a CV is being built; try again when it's done")
        try:
            report = persona_cv.build(key, state=self.state, persona_path=self.persona, base=self.cv_base,
                                      ask_model=ask, settings=settings)
        finally:
            self.cv_lock.release()
        entry = self._load_seen()[1].get(key) or {}
        return {"cv": self._cv_info(entry), "pages": report["pages"], "over_page_limit": report["over_page_limit"],
                "tailoring": report["tailoring"], "layout": report["layout"]}

    def apply_lead(self, key: str, confirm_review: bool = False) -> dict:
        with self.lock:
            return applications.prepare(key, state=self.state, tracker=self.tracker, cv_base=self.cv_base,
                                        root=self.root, confirm_review=bool(confirm_review))

    def mark_applied(self, key: str) -> dict:
        with self.lock:
            return applications.mark_applied(key, state=self.state, tracker=self.tracker)

    def add_outreach(self, item) -> dict:
        with self.lock:
            return outreach.add(self.outreach, item)

    def draft_outreach(self, key: str, kind, contact=None) -> dict:
        """Claude drafts a cold email or referral ask for one lead, checked; it's stored as a draft."""
        if kind not in outreach_draft.KINDS:
            raise ValueError("kind must be cold or referral")
        if not self.draft_lock.acquire(blocking=False):
            raise Busy("a draft is being written; try again when it's done")
        try:  # the Claude call (up to its step's timeout) holds no lock the other writes wait on
            item = outreach_draft.prepare(key, kind, state=self.state, store=self.outreach,
                                          persona_path=self.persona, cv_base=self.cv_base, contact=contact,
                                          settings=self._settings())
        finally:
            self.draft_lock.release()
        with self.lock:
            return outreach.add(self.outreach, item)

    def mark_outreach(self, item_id, status, follow_up=None) -> dict:
        if status not in OUTREACH_STATUSES:
            raise ValueError("status must be sent, replied or closed")
        with self.lock:
            return outreach.mark(self.outreach, item_id, status, self._settings().get("outreach"),
                                 follow_up=follow_up if isinstance(follow_up, int) else None)

    def draft_follow_ups(self) -> dict:
        with self.lock:
            return outreach.due(self.outreach, self._settings().get("outreach"), write=True)

    # -- writing (each one a local file change, nothing else)
    def set_decision(self, key: str, decision) -> dict:
        if decision is not None and decision not in DECISIONS:
            raise ValueError("decision must be shortlist, skip or null")
        result = {"key": key, "user_decision": decision}
        with self._writing_jobs():
            doc, seen = self._load_seen()
            entry = seen.get(key)
            if not isinstance(entry, dict):
                raise LookupError("no such lead")
            if decision is None:
                entry.pop("user_decision", None)
                entry.pop("user_decision_date", None)
            else:
                entry["user_decision"] = decision
                entry["user_decision_date"] = date.today().isoformat()
            save_state(self.state, doc)
            if self.source == "notion":
                # Saved here either way; a row Notion can't take now gets it on the next sync.
                try:
                    if not self._make_store().set_decision(key, decision):
                        result["notion_pending"] = True  # no row yet; the next sync adds it with this
                except (ValueError, notion_store.NotionError, OSError) as exc:
                    result["notion_error"] = str(exc)[:300]
                self._forget_notion()
        return result

    def save_filters(self, config: dict) -> dict:
        if not isinstance(config, dict):
            raise ValueError("filters must be an object")
        merged = job_filters._deep_merge(job_filters.DEFAULTS, config)
        self._refuse_broken(self.filters)
        with self._writing_jobs():
            job_filters.save_config(self.filters, merged)  # validates first; raises ValueError
            counts = {}
            if self.state.is_file():
                doc, seen = self._load_seen()
                counts = job_filters.rescreen(seen, merged)
                if counts.get("updated"):  # a reason's new wording is saved too, not only a new verdict
                    save_state(self.state, doc)
        self._forget_notion()
        return {"saved": True, "rescreen": counts}

    def _refuse_broken(self, path: Path) -> None:
        """Never save over a settings file that can't be read: what it held would be lost."""
        _, broken = self._read_doc(path)
        if broken:
            raise ValueError(f"{broken}. Fix or delete {path.name} by hand first, so nothing in it is lost.")

    def add_lead(self, lead) -> dict:
        """Store a posting the user found themselves, through the same filters and fit score as a run."""
        paths = pipeline.Paths(settings=self.pipeline_settings, filters=self.filters, fit_profile=self.fit_profile,
                               watchlist=self.watchlist, state=self.state, tracker=self.tracker,
                               last_run=self.root / "job_scraper" / "last_run.json", lock=self.run_lock,
                               portals=self.root / ".agents" / "skills")
        with self._writing_jobs():
            report = pipeline.store_lead(paths, lead)
        self._forget_notion()
        if not report.get("added"):
            reason = "you've applied to it" if report.get("already_applied") else "it's already in your leads"
            return {"added": None, "reason": reason}
        key = report["added"][0]
        return {"added": key, "verdict": (report.get("verdicts") or {}).get(key)}

    def save_pipeline(self, config: dict) -> dict:
        """Write pipeline_settings.json: only what differs from the defaults, after checking it.

        No Claude Code command (reading.command and the other steps' commands) is taken from the
        page: each runs Claude Code on a schedule, so it changes only by hand in the file.
        """
        if not isinstance(config, dict):
            raise ValueError("settings must be an object")
        self._refuse_broken(self.pipeline_settings)
        doc, _ = self._read_doc(self.pipeline_settings)
        current = pipeline._merge(pipeline.DEFAULT_SETTINGS, doc or {})
        config = {k: v for k, v in config.items() if k != "_comment"}
        merged = pipeline._merge(pipeline.DEFAULT_SETTINGS, config)
        for step in pipeline.CLAUDE_STEPS:
            if not isinstance(merged.get(step), dict) or not isinstance(current.get(step), dict):
                raise ValueError(f"{step} must be an object")
            merged[step]["command"] = current[step].get("command")
        pipeline.validate_settings(merged)  # raises ValueError naming every problem
        out = _changes(merged, pipeline.DEFAULT_SETTINGS)
        comment = (doc or {}).get("_comment") or _example_comment(self.root / "pipeline_settings.example.json")
        with self.lock:
            _write_json(self.pipeline_settings, {**({"_comment": comment} if comment else {}), **out})
        return {"saved": True}

    def save_fit_profile(self, profile: dict) -> dict:
        """Write fit_profile.json after checking it, then score stored leads again."""
        if not isinstance(profile, dict) or not isinstance(profile.get("skills"), list):
            raise ValueError("the profile must hold a skills list")
        skills = []
        for item in profile["skills"]:
            if not isinstance(item, dict):
                raise ValueError("each skill must be an object")
            skill = {"name": str(item.get("name") or "").strip(), "level": item.get("level", "working")}
            aliases = item.get("aliases") or []
            if aliases:
                skill["aliases"] = aliases
            skills.append(skill)
        out = {"skills": skills}
        weights = profile.get("weights") or {}
        if not isinstance(weights, dict):
            raise ValueError("weights must be an object")
        changed = {k: v for k, v in weights.items() if fit_score.DEFAULT_WEIGHTS.get(k) != v}
        if changed:
            out["weights"] = changed
        checked = fit_score.validate_profile(out)  # raises ValueError
        self._refuse_broken(self.fit_profile)
        doc, _ = self._read_doc(self.fit_profile)
        comment = (doc or {}).get("_comment") or _example_comment(self.root / "fit_profile.example.json")
        with self._writing_jobs():
            _write_json(self.fit_profile, {**({"_comment": comment} if comment else {}), **out})
            counts = {}
            if self.state.is_file():
                doc, seen = self._load_seen()
                counts = fit_score.rescore(seen, checked)
                if counts.get("changed"):
                    save_state(self.state, doc)
        self._forget_notion()
        return {"saved": True, "rescore": counts}

    def save_watchlist(self, companies) -> dict:
        if not isinstance(companies, list):
            raise ValueError("companies must be a list")
        # The page offers a region on every row; it means something only for a Lever board.
        companies = [{k: v for k, v in c.items() if k != "region" or c.get("ats") == "lever"} if isinstance(c, dict)
                     else c for c in companies]
        entries = company_feeds.validate_entries(companies)  # raises ValueError
        self._refuse_broken(self.watchlist)
        doc, _ = self._read_doc(self.watchlist)
        comment = (doc or {}).get("_comment") or _example_comment(self.root / "job_watchlist.example.json")
        # A board's region matters only on Lever, so the others keep the file's own shape.
        out = [e if e["ats"] == "lever" else {k: v for k, v in e.items() if k != "region"} for e in entries]
        with self.lock:
            _write_json(self.watchlist, {**({"_comment": comment} if comment else {}), "companies": out})
        return {"saved": True, "companies": len(out)}

    def set_mark(self, rel: str, mark) -> dict:
        if mark is not None and mark not in MARKS:
            raise ValueError("mark must be approved, rejected or null")
        if not self.safe_file(rel):
            raise LookupError("no such draft")
        with self.lock:
            marks = self._read_marks()
            if mark is None:
                marks.pop(rel, None)
            else:
                marks[rel] = {"mark": mark, "date": date.today().isoformat()}
            _write_json(self.marks, marks)
        return {"path": rel, "mark": mark}

    def safe_file(self, rel: str) -> Path | None:
        """The draft file at `rel`, or None unless it is an allowlisted, real file in the repo."""
        if not isinstance(rel, str) or "\\" in rel or rel.startswith("/") or ".." in rel.split("/"):
            return None
        if not self.draft_kind(rel):
            return None
        path = self.root / rel
        if path.is_symlink() or not path.is_file():
            return None
        try:
            path.resolve().relative_to(self.root)
        except ValueError:
            return None
        return path


def _write_json(path: Path, data) -> None:
    """Atomic replace, so a crash never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.stem}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _changes(value: dict, default: dict) -> dict:
    """What in `value` differs from `default`; nested objects compare key by key."""
    out = {}
    for key, item in value.items():
        base = default.get(key)
        if isinstance(item, dict) and isinstance(base, dict):
            nested = _changes(item, base)
            if nested:
                out[key] = nested
        elif key not in default or item != base:
            out[key] = item
    return out


def _example_comment(path: Path) -> str | None:
    try:
        comment = json.loads(path.read_text(encoding="utf-8")).get("_comment")
    except (OSError, ValueError, AttributeError):
        return None
    return comment if isinstance(comment, str) else None


def _shell_version() -> str:
    """Changes whenever a file of the page does, so an installed app picks up the new one."""
    digest = hashlib.sha256()
    for name, _ in sorted(STATIC_FILES.values()):
        digest.update(name.encode() + b"\0" + (STATIC / name).read_bytes())
    return digest.hexdigest()[:16]


def make_handler(ws: Workspace, token: str, port_ref: dict, allowed_hosts: tuple = ()):
    class Handler(BaseHTTPRequestHandler):
        server_version = "JobSearchDashboard"
        sys_version = ""

        def log_message(self, fmt, *args):  # quiet: no request log in the terminal
            pass

        # -- guards
        def _host_ok(self) -> bool:
            # Tailscale marks requests that came in from the public internet through Funnel; never those.
            if self.headers.get("Tailscale-Funnel-Request"):
                return False
            host = (self.headers.get("Host") or "").lower()
            port = port_ref["port"]
            # An allowed name is one you serve over HTTPS yourself, such as with Tailscale Serve.
            return host in (f"127.0.0.1:{port}", f"localhost:{port}", *allowed_hosts,
                            *(f"{h}:443" for h in allowed_hosts))

        def _origin_ok(self) -> bool:
            origin = self.headers.get("Origin")
            if origin is None:
                return True
            port = port_ref["port"]
            return origin in (f"http://127.0.0.1:{port}", f"http://localhost:{port}",
                              *(f"https://{h}" for h in allowed_hosts))

        def _send(self, status, body: bytes, ctype: str, csp: str = PAGE_CSP, extra=None):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Content-Security-Policy", csp)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, status, payload):
            self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def _error(self, status, message):
            self._json(status, {"error": message})

        def handle_one_request(self):
            # An unexpected error answers 500 with a message instead of dropping
            # the connection, so the page can say what went wrong.
            try:
                super().handle_one_request()
            except (ConnectionError, TimeoutError):
                raise
            except Exception as exc:  # noqa: BLE001
                try:
                    self._error(HTTPStatus.INTERNAL_SERVER_ERROR, f"unexpected error: {exc}")
                except Exception:  # noqa: BLE001  (headers already sent; nothing more to do)
                    pass

        # -- GET
        def do_GET(self):
            if not self._host_ok():
                return self._error(HTTPStatus.FORBIDDEN, "open the dashboard at 127.0.0.1")
            path = urlsplit(self.path).path
            if path in STATIC_FILES:
                name, ctype = STATIC_FILES[path]
                body = (STATIC / name).read_bytes()
                if name == "index.html":
                    body = body.replace(b"__TOKEN__", token.encode("ascii"))
                elif name == "sw.js":
                    body = body.replace(b"__VERSION__", shell_version.encode("ascii"))
                return self._send(HTTPStatus.OK, body, ctype)
            if path == "/api/state":
                # Fresh data reads Notion now, so only the page itself, which carries the token, may ask.
                fresh = ("1" in parse_qs(urlsplit(self.path).query).get("fresh", [])
                         and secrets.compare_digest(self.headers.get("X-Dashboard-Token") or "", token))
                try:
                    return self._json(HTTPStatus.OK, ws.snapshot(fresh=fresh))
                except (ValueError, OSError, json.JSONDecodeError) as exc:
                    return self._error(HTTPStatus.INTERNAL_SERVER_ERROR, f"could not read your files: {exc}")
            if path.startswith("/files/"):
                target = ws.safe_file(unquote(path[len("/files/"):]))
                if target is None:
                    return self._error(HTTPStatus.NOT_FOUND, "no such draft")
                ctype = CONTENT_TYPES.get(target.suffix.lower(), "text/plain; charset=utf-8")
                csp = {".pdf": FILE_CSP, ".html": CV_HTML_CSP}.get(target.suffix.lower(), TEXT_CSP)
                return self._send(HTTPStatus.OK, target.read_bytes(), ctype, csp=csp,
                                  extra={"Content-Disposition": "inline"})
            return self._error(HTTPStatus.NOT_FOUND, "not found")

        do_HEAD = do_GET

        # -- POST (local file changes only)
        def do_POST(self):
            if not self._host_ok() or not self._origin_ok():
                return self._error(HTTPStatus.FORBIDDEN, "requests must come from the dashboard page")
            if not secrets.compare_digest(self.headers.get("X-Dashboard-Token") or "", token):
                return self._error(HTTPStatus.FORBIDDEN, "missing or wrong dashboard token; reload the page")
            if not (self.headers.get("Content-Type") or "").startswith("application/json"):
                return self._error(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "send JSON")
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if not 0 < length <= MAX_BODY:
                return self._error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "request body too large or empty")
            try:
                data = json.loads(self.rfile.read(length).decode("utf-8"))
                if not isinstance(data, dict):
                    raise ValueError("send a JSON object")
                path = urlsplit(self.path).path
                if path == "/api/leads/decision":
                    result = ws.set_decision(str(data.get("key")), data.get("decision"))
                elif path == "/api/filters":
                    result = ws.save_filters(data.get("filters"))
                elif path == "/api/drafts/mark":
                    result = ws.set_mark(data.get("path"), data.get("mark"))
                elif path == "/api/leads/add":
                    result = ws.add_lead(data.get("lead"))
                elif path == "/api/settings/pipeline":
                    result = ws.save_pipeline(data.get("settings"))
                elif path == "/api/settings/fit-profile":
                    result = ws.save_fit_profile(data.get("profile"))
                elif path == "/api/settings/watchlist":
                    result = ws.save_watchlist(data.get("companies"))
                elif path == "/api/cv/build":
                    result = ws.build_cv(str(data.get("key")), data.get("claude") is True)
                elif path == "/api/apply":
                    result = ws.apply_lead(str(data.get("key")), data.get("confirm_review") is True)
                elif path == "/api/apply/applied":
                    result = ws.mark_applied(str(data.get("key")))
                elif path == "/api/outreach/add":
                    result = ws.add_outreach(data.get("item"))
                elif path == "/api/outreach/draft":
                    result = ws.draft_outreach(str(data.get("key")), data.get("kind"), data.get("contact"))
                elif path == "/api/outreach/mark":
                    result = ws.mark_outreach(data.get("id"), data.get("status"), data.get("follow_up"))
                elif path == "/api/outreach/follow-ups":
                    result = ws.draft_follow_ups()
                elif path == "/api/projects/tier":
                    result = ws.set_project_tier(data.get("name"), data.get("tier"))
                else:
                    return self._error(HTTPStatus.NOT_FOUND, "not found")
            except LookupError as exc:
                return self._error(HTTPStatus.NOT_FOUND, str(exc).strip("'"))
            except Busy as exc:
                return self._error(HTTPStatus.CONFLICT, str(exc))
            except (ValueError, TypeError, UnicodeDecodeError) as exc:
                return self._error(HTTPStatus.BAD_REQUEST, str(exc))
            except RuntimeError as exc:  # Typst failed to compile a CV, or Claude gave no answer
                return self._error(HTTPStatus.INTERNAL_SERVER_ERROR, str(exc)[:400])
            except OSError as exc:
                return self._error(HTTPStatus.INTERNAL_SERVER_ERROR, f"could not write the file: {exc.strerror or exc}")
            return self._json(HTTPStatus.OK, result)

    shell_version = _shell_version()
    return Handler


def allowed_host(name: str) -> str:
    """A host name for --allow-host, lower-cased. Raises ValueError for anything else."""
    name = (name or "").strip().lower().rstrip(".")
    if not HOST_NAME.match(name) or name == "localhost":
        raise ValueError(f"{name!r} is not a host name (give one like laptop.tailnet-name.ts.net)")
    return name


def serve(root: Path, port: int, host: str = "127.0.0.1", source: str = "local", make_store=None,
          allowed_hosts=()):
    """Build the server (not started). Returns (server, token)."""
    token = secrets.token_urlsafe(24)
    port_ref = {"port": port}
    ws = Workspace(root, source=source, make_store=make_store)
    hosts = tuple(allowed_host(h) for h in allowed_hosts)
    server = ThreadingHTTPServer((host, port), make_handler(ws, token, port_ref, hosts))
    port_ref["port"] = server.server_address[1]
    return server, token


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if getattr(stream, "reconfigure", None):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--open", action="store_true", help="open the dashboard in your browser")
    parser.add_argument("--allow-host", action="append", default=[], metavar="NAME",
                        help="also answer to this host name, one you serve over HTTPS yourself, such as with "
                             "Tailscale Serve, so a phone can open and install the dashboard (DASHBOARD.md)")
    parser.add_argument("--source", choices=SOURCES, default="local",
                        help="where jobs come from: seen_jobs.json (local) or your Notion database (notion)")
    parser.add_argument("--root", type=Path, default=ROOT, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    try:
        server, _ = serve(args.root, args.port, source=args.source, allowed_hosts=args.allow_host)
    except ValueError as exc:
        print(f"dashboard: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"dashboard: cannot listen on 127.0.0.1:{args.port} ({exc.strerror}); try --port {args.port + 1}",
              file=sys.stderr)
        return 1
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"Job search dashboard: {url}  (local only; Ctrl+C to stop)")
    for name in args.allow_host:
        print(f"Also answers at https://{allowed_host(name)}/ when you serve it there over HTTPS")
    if args.open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
