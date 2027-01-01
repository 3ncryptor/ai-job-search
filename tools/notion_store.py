#!/usr/bin/env python3
"""Notion as the store your dashboard reads: one database row per job.

`/notion-sync` publishes ranked jobs through the Notion MCP server, which only
works inside an interactive Claude session. A scheduled run and the dashboard
have none, so this talks to Notion's REST API with an internal integration
token instead:

  1. Create an integration at https://www.notion.so/my-integrations and copy
     its token into NOTION_TOKEN, in your environment or in the repo's .env
     (gitignored). The token is never written anywhere else or sent to the
     browser.
  2. Share one Notion page with the integration, then run
     `python3 tools/notion_store.py setup --parent <that page's link>`, which
     creates the "Job Search Pipeline" database under it.
  3. `python3 tools/notion_store.py sync` (the pipeline runs it after each run
     when notion.enabled is on in pipeline_settings.json).

What syncs: every job in job_scraper/seen_jobs.json that your filters did not
fail (all of them with --include-failed), as typed properties: title, company,
link, dates, pay, location, filter verdict, fit score and skills, rank, status
and your decision. Rows are matched on Key and only changed rows are written.
One field flows back: Decision (shortlist or skip), set in the dashboard or in
Notion. A change made in Notion since the last sync wins, even when the local
decision changed too; otherwise the local one is pushed. Rows you add by hand
(no Key) are never touched. Posting text, your profile and your documents
never leave the computer. job_scraper/seen_jobs.json stays the local cache,
so nothing is lost when Notion is out of reach.

Usage:
  python3 tools/notion_store.py setup --parent <page link or id>
  python3 tools/notion_store.py sync [--include-failed]
  python3 tools/notion_store.py status

Stdlib only.
"""

import argparse
import hashlib
import http.client
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rank_state import STATE, load_state, save_state  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SYNC_STATE = ROOT / "job_scraper" / "notion_store.json"
DOTENV = ROOT / ".env"
API = "https://api.notion.com/v1"
NOTION_VERSION = "2022-06-28"
DATABASE_TITLE = "Job Search Pipeline"
MAX_TEXT = 2000  # Notion's limit for one rich text run
MAX_ATTEMPTS = 5
WRITE_PAUSE = 0.35  # Notion allows about three requests a second
MAX_BYTES = 20 * 1024 * 1024  # one reply; a page of 100 rows is far smaller
TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{20,200}")
DECISIONS = ("shortlist", "skip")
# Where Notion serves its pages; links copied in the app today are app.notion.com/p/<id>.
NOTION_HOSTS = ("notion.so", "www.notion.so", "notion.com", "www.notion.com", "app.notion.com")
TOKEN_HELP = ("set NOTION_TOKEN to your integration's token (create one at https://www.notion.so/my-integrations), "
              "in your environment or in the repo's .env")

# name -> Notion property type. "Key" is the dedup anchor and is never edited by hand.
PROPERTIES = {
    "Name": "title", "Title": "rich_text", "Company": "rich_text", "Key": "rich_text", "URL": "url",
    "Location": "rich_text", "Pay": "rich_text", "Posted": "date", "First seen": "date", "Deadline": "date",
    "Status": "select", "Filter verdict": "select", "Remote label": "select", "Fit": "select",
    "Fit score": "number", "Fit basis": "select", "Matched skills": "rich_text", "Missing skills": "rich_text",
    "Score": "number", "Verdict": "select", "Ranked": "date", "Source": "select", "Decision": "select",
}


# The queue the Vercel dashboard writes and the worker (tools/worker.py) reads: a job's row
# asks for work with Request, and the worker answers in Request status, Request result and CV file.
# They aren't in PROPERTIES, so a sync never overwrites a request with the local row.
REQUESTS = ("Build CV", "Draft cold email", "Ask for a referral")
REQUEST_STATUSES = ("queued", "running", "done", "failed")
REQUEST_PROPERTIES = {"Request": "select", "Request note": "rich_text", "Request status": "select",
                      "Request result": "rich_text", "CV file": "files"}


class NotFound:
    """What a request for a missing object returns."""


ROW_ERRORS = (400, 404, 409, 422)  # what Notion says about one row's write; anything else stops a sync


class NotionError(Exception):
    """Notion refused a request; the message is safe to show (it never holds the token).

    `status` is Notion's HTTP status, or None when no answer came.
    """

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


# --------------------------------------------------------------------------- API

def find_token(dotenv: Path | None = None) -> str | None:
    """NOTION_TOKEN from the environment, or from a .env file.

    Raises ValueError, without the value, when it isn't shaped like a token: a stray
    newline in it would otherwise end up in an error message.
    """
    value = os.environ.get("NOTION_TOKEN", "").strip()
    if not value:
        try:
            lines = Path(dotenv or DOTENV).read_text(encoding="utf-8").splitlines()
        except OSError:
            lines = []
        for line in lines:
            match = re.match(r"\s*(?:export\s+)?NOTION_TOKEN\s*=\s*(.*?)\s*$", line)
            if match:
                value = match.group(1)
                quoted = re.fullmatch(r"(['\"])(.*)\1", value)
                value = quoted.group(2) if quoted else value.split(" #", 1)[0].strip()
                break
    if not value:
        return None
    if not TOKEN_RE.fullmatch(value):
        raise ValueError("NOTION_TOKEN doesn't look like a Notion token (letters, digits, _ and -); "
                         "copy it again from https://www.notion.so/my-integrations")
    return value


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """The API never redirects; following one would send the token to another host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class NotionApi:
    """Calls to api.notion.com with the integration token."""

    def __init__(self, token: str, sleep=time.sleep, timeout: float = 30, attempts: int = MAX_ATTEMPTS):
        self._token = token
        self._sleep = sleep
        self._timeout = timeout
        self._attempts = max(1, attempts)
        self._urlopen = urllib.request.build_opener(_NoRedirect).open

    def __call__(self, method: str, path: str, body=None):
        """The reply as a dict, or NotFound for a 404. Raises NotionError."""
        if not path.startswith("/") or "://" in path or ".." in path:
            raise ValueError(f"not a Notion API path: {path[:60]!r}")
        data = json.dumps(body).encode("utf-8") if body is not None else None
        # A create that timed out may still have happened, so only a 429 (refused
        # before any work) is retried for one; reads and updates are safe to repeat.
        repeatable = method != "POST" or path.endswith("/query")
        for attempt in range(self._attempts):
            last = attempt + 1 == self._attempts
            request = urllib.request.Request(API + path, data=data, method=method, headers={
                "Authorization": f"Bearer {self._token}", "Notion-Version": NOTION_VERSION,
                "Content-Type": "application/json"})
            try:
                with self._urlopen(request, timeout=self._timeout) as response:
                    raw = response.read(MAX_BYTES + 1)
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    return NotFound()
                if (exc.code == 429 or (exc.code >= 500 and repeatable)) and not last:
                    self._sleep(_wait(exc, attempt))
                    continue
                raise NotionError(f"Notion answered {exc.code}: {_message(exc)}", exc.code) from None
            except (OSError, http.client.HTTPException) as exc:  # URLError is an OSError
                if repeatable and not last:
                    self._sleep(float(2 ** attempt))
                    continue
                reason = getattr(exc, "reason", None)
                detail = reason if isinstance(reason, str) else type(exc).__name__
                raise NotionError(f"could not reach Notion ({detail})") from None
            except ValueError:  # a malformed request; its message may quote the token header
                raise NotionError("could not send the request to Notion") from None
            if len(raw) > MAX_BYTES:
                raise NotionError("Notion's reply was too large")
            try:
                result = json.loads(raw.decode("utf-8") or "{}")
            except ValueError:
                raise NotionError("Notion's reply wasn't JSON") from None
            if not isinstance(result, dict):
                raise NotionError("Notion's reply wasn't an object")
            return result
        raise NotionError("Notion kept refusing the request")

    def send_file(self, upload_id: str, filename: str, data: bytes, content_type: str) -> dict:
        """Send a file's bytes to a file upload made with POST /file_uploads. Raises NotionError."""
        if not re.fullmatch(r"[0-9a-fA-F-]{32,36}", upload_id or ""):
            raise ValueError("not a Notion file upload id")
        boundary = "----ai-job-search-" + os.urandom(12).hex()
        safe = re.sub(r'[^A-Za-z0-9._-]', "_", filename)[:100] or "file"
        body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{safe}\"\r\n"
                f"Content-Type: {content_type}\r\n\r\n").encode("ascii") + data + f"\r\n--{boundary}--\r\n".encode()
        request = urllib.request.Request(f"{API}/file_uploads/{upload_id}/send", data=body, method="POST", headers={
            "Authorization": f"Bearer {self._token}", "Notion-Version": NOTION_VERSION,
            "Content-Type": f"multipart/form-data; boundary={boundary}"})
        try:
            with self._urlopen(request, timeout=self._timeout) as response:
                raw = response.read(MAX_BYTES + 1)
        except urllib.error.HTTPError as exc:
            raise NotionError(f"Notion answered {exc.code}: {_message(exc)}", exc.code) from None
        except (OSError, http.client.HTTPException):
            raise NotionError("could not reach Notion to send the file") from None
        try:
            result = json.loads(raw.decode("utf-8") or "{}")
        except ValueError:
            raise NotionError("Notion's reply wasn't JSON") from None
        return result if isinstance(result, dict) else {}


def _wait(exc, attempt: int) -> float:
    try:
        wait = float(exc.headers.get("Retry-After") or 2 ** attempt)
    except (AttributeError, TypeError, ValueError):
        wait = float(2 ** attempt)
    return min(30.0, max(0.0, wait))


def _message(exc) -> str:
    try:
        return " ".join(str(json.loads(exc.read(65536).decode("utf-8")).get("message")).split())[:300]
    except (ValueError, AttributeError, OSError):
        return exc.reason if isinstance(exc.reason, str) else "no detail"


# --------------------------------------------------------------------------- mapping

def _cut(text: str, limit: int = MAX_TEXT) -> str:
    """Text cut to Notion's limit, which counts UTF-16 code units, not characters."""
    if len(text.encode("utf-16-le")) <= limit * 2:
        return text
    out, units = [], 0
    for char in text:
        units += 2 if ord(char) > 0xFFFF else 1
        if units > limit:
            break
        out.append(char)
    return "".join(out)


def _text(value) -> dict:
    text = value if isinstance(value, str) else ""
    return {"rich_text": [{"text": {"content": _cut(text)}}] if text else []}


def _select(value) -> dict:
    # Notion option names may not hold commas.
    name = " ".join(str(value).replace(",", " ").split())[:100] if value not in (None, "") else ""
    return {"select": {"name": name} if name else None}


def _date(value) -> dict:
    ok = isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value)
    try:
        ok = ok and date.fromisoformat(value)
    except ValueError:
        ok = False
    return {"date": {"start": value} if ok else None}


def _number(value) -> dict:
    ok = isinstance(value, (int, float)) and not isinstance(value, bool)
    return {"number": value if ok else None}


def _url(value) -> dict:
    ok = isinstance(value, str) and urlsplit(value).scheme in ("http", "https") and len(value) <= MAX_TEXT
    return {"url": value if ok else None}


def _skills(value) -> str:
    return ", ".join(str(v) for v in value) if isinstance(value, list) else ""


def properties(key: str, entry: dict) -> dict:
    """One seen_jobs.json entry as the database row's properties."""
    title, company = entry.get("title") or "", entry.get("company") or ""
    name = f"{title} — {company}" if company else title
    return {
        "Name": {"title": [{"text": {"content": _cut(name)}}]},
        "Title": _text(title), "Company": _text(company), "Key": _text(key), "URL": _url(entry.get("url")),
        "Location": _text(entry.get("location")), "Pay": _text(entry.get("salary")),
        "Posted": _date(entry.get("posted_date")), "First seen": _date(entry.get("first_seen")),
        "Deadline": _date(entry.get("deadline")), "Status": _select(entry.get("status")),
        "Filter verdict": _select(entry.get("filter_verdict")), "Remote label": _select(entry.get("remote_label")),
        "Fit": _select(entry.get("fit")), "Fit score": _number(entry.get("fit_score")),
        "Fit basis": _select(entry.get("fit_basis")), "Matched skills": _text(_skills(entry.get("fit_matched"))),
        "Missing skills": _text(_skills(entry.get("fit_missing"))), "Score": _number(entry.get("rank_score")),
        "Verdict": _select(entry.get("rank_verdict")), "Ranked": _date(entry.get("rank_date")),
        "Source": _select(entry.get("portal")),
        "Decision": _select(entry.get("user_decision") if entry.get("user_decision") in DECISIONS else None),
    }


def read_text(prop) -> str:
    if not isinstance(prop, dict):
        return ""
    parts = prop.get("title") or prop.get("rich_text") or []
    return "".join(p.get("plain_text") or (p.get("text") or {}).get("content", "") for p in parts
                   if isinstance(p, dict))


def _read_select(prop):
    value = prop.get("select") if isinstance(prop, dict) else None
    return value.get("name") if isinstance(value, dict) else None


def _read_value(prop, kind):
    if not isinstance(prop, dict):
        return None
    if kind in ("title", "rich_text"):
        return read_text(prop) or None
    if kind == "select":
        return _read_select(prop)
    if kind == "date":
        return (prop.get("date") or {}).get("start")
    return prop.get(kind)  # number, url


def row(page: dict) -> dict:
    """A database row as a job."""
    props = page.get("properties") or {}
    value = {name: _read_value(props.get(name), kind) for name, kind in PROPERTIES.items()}
    split = lambda text: [s.strip() for s in (text or "").split(",") if s.strip()]  # noqa: E731
    return {
        "key": value["Key"], "page_id": page.get("id"), "page_url": page.get("url"), "title": value["Title"],
        "company": value["Company"], "url": value["URL"], "location": value["Location"], "salary": value["Pay"],
        "posted_date": value["Posted"], "first_seen": value["First seen"], "deadline": value["Deadline"],
        "status": value["Status"], "filter_verdict": value["Filter verdict"], "remote_label": value["Remote label"],
        "fit": value["Fit"], "fit_score": value["Fit score"], "fit_basis": value["Fit basis"],
        "fit_matched": split(value["Matched skills"]), "fit_missing": split(value["Missing skills"]),
        "rank_score": value["Score"], "rank_verdict": value["Verdict"], "rank_date": value["Ranked"],
        "portal": value["Source"], "user_decision": value["Decision"] if value["Decision"] in DECISIONS else None,
        # What the hosted dashboard queued for the worker, and the worker's answer.
        "request": _read_select(props.get("Request")), "request_status": _read_select(props.get("Request status")),
        "request_result": read_text(props.get("Request result")) or None, "cv_file": _file_url(props.get("CV file")),
    }


def _file_url(prop) -> str | None:
    """The first file's link in a files property (Notion's links to uploads expire after an hour)."""
    files = prop.get("files") if isinstance(prop, dict) and isinstance(prop.get("files"), list) else []
    for item in files:
        inner = item.get(item.get("type")) if isinstance(item, dict) else None
        url = inner.get("url") if isinstance(inner, dict) else None
        if isinstance(url, str) and url.startswith("https://"):
            return url
    return None


def page_id_from(target: str) -> str:
    """The page id in a Notion page link or a bare id, dashed. Raises ValueError."""
    target = (target or "").strip()
    parts = urlsplit(target)
    if parts.scheme:
        host = (parts.hostname or "").lower()
        if parts.scheme != "https" or not (host in NOTION_HOSTS or host.endswith(".notion.site")):
            raise ValueError("give the link of a Notion page (Share > Copy link) or its 32-character id")
        target = parts.path.rstrip("/").rsplit("/", 1)[-1]
    match = re.search(r"([0-9a-f]{32})$", target.replace("-", "").lower())
    if not match:
        raise ValueError("no Notion page id found; copy the page's link from Share > Copy link")
    raw = match.group(1)
    return f"{raw[:8]}-{raw[8:12]}-{raw[12:16]}-{raw[16:20]}-{raw[20:]}"


# --------------------------------------------------------------------------- store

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


class NotionStore:
    def __init__(self, api, state: Path = STATE, sync_state: Path = SYNC_STATE, sleep=time.sleep,
                 include_failed: bool = False):
        self.api, self.state, self.sync_state = api, Path(state), Path(sync_state)
        self.sleep, self.include_failed = sleep, include_failed

    def _load(self) -> dict:
        try:
            doc = json.loads(self.sync_state.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"cannot read {self.sync_state}: {exc}") from exc
        return doc if isinstance(doc, dict) else {}

    def _write(self, method, path, body):
        result = self.api(method, path, body)
        self.sleep(WRITE_PAUSE)
        return result

    def setup(self, parent: str) -> dict:
        """Create the database under a page shared with the integration."""
        saved = self._load()
        if saved.get("database_id"):
            raise ValueError(f"already set up: {saved.get('database_url') or saved['database_id']}")
        page = page_id_from(parent)
        body = {"parent": {"type": "page_id", "page_id": page},
                "title": [{"type": "text", "text": {"content": DATABASE_TITLE}}],
                "properties": {name: {kind: {}} for name, kind in PROPERTIES.items()}}
        db = self._write("POST", "/databases", body)
        if isinstance(db, NotFound) or not isinstance(db, dict) or not db.get("id"):
            raise ValueError("Notion can't see that page; share it with your integration (page menu > Connections)")
        _write_json(self.sync_state, {"database_id": db["id"], "database_url": db.get("url"), "rows": {}})
        return db

    def _database(self, saved: dict, repair: bool = True) -> tuple[str, bool]:
        """The database id, and whether its Decision column was there, as a select, before this call.

        With `repair`, columns the store needs and the database lacks are added.
        """
        db_id = saved.get("database_id")
        if not db_id:
            raise ValueError("no Notion database yet; run `python3 tools/notion_store.py setup --parent <page link>`")
        db = self.api("GET", f"/databases/{db_id}")
        if isinstance(db, NotFound):
            raise ValueError("the Notion database no longer exists or isn't shared with the integration; "
                             "delete job_scraper/notion_store.json and run setup again")
        props = db.get("properties") if isinstance(db.get("properties"), dict) else {}
        decision = props.get("Decision")
        can_pull = isinstance(decision, dict) and decision.get("type") == "select"
        missing = {n: {k: {}} for n, k in {**PROPERTIES, **REQUEST_PROPERTIES}.items() if n not in props}
        if missing and repair:
            self._write("PATCH", f"/databases/{db_id}", {"properties": missing})
        return db_id, can_pull

    def _pages(self, db_id: str) -> list:
        """Every live row; archived and trashed ones are left out."""
        pages, cursor, cursors = [], None, set()
        while True:
            body = {"page_size": 100, **({"start_cursor": cursor} if cursor else {})}
            result = self.api("POST", f"/databases/{db_id}/query", body)
            if isinstance(result, NotFound):
                raise ValueError("the Notion database no longer exists")
            results = result.get("results") if isinstance(result.get("results"), list) else []
            pages += [p for p in results if isinstance(p, dict) and isinstance(p.get("id"), str)
                      and not p.get("archived") and not p.get("in_trash")]
            cursor = result.get("next_cursor")
            if not result.get("has_more") or not isinstance(cursor, str) or cursor in cursors:
                return pages
            cursors.add(cursor)

    def view(self) -> dict:
        """The jobs as the next sync would leave them, by key, read without writing anything.

        Each comes from its Notion row, or from seen_jobs.json where the job changed here
        since the last sync. A decision changed in Notion since then wins, as in sync().
        Rows without a Key are left out.
        """
        saved = self._load()
        db_id, can_pull = self._database(saved, repair=False)
        known = saved.get("rows") if isinstance(saved.get("rows"), dict) else {}
        _, seen = _load_seen(self.state)
        jobs = {}
        for page in self._pages(db_id):
            remote = row(page)
            key = remote["key"]
            if not key or key in jobs:
                continue
            entry, last = seen.get(key), known.get(key) if isinstance(known.get(key), dict) else {}
            job = remote
            if isinstance(entry, dict):
                # The same rules as sync(): a decision it would pull, and the local row it would push.
                decision = _read_select((page.get("properties") or {}).get("Decision"))
                pull = can_pull and decision != last.get("decision") and (decision in DECISIONS or decision is None)
                props = properties(key, entry)
                if not can_pull or pull or _digest(props) != last.get("hash"):
                    job = row({"properties": props})
                local = entry.get("user_decision")
                job["user_decision"] = decision if pull else local if local in DECISIONS else None
            job["page_url"] = remote["page_url"]
            jobs[key] = job
        return jobs

    # -- the queue
    def queued(self) -> list:
        """The requests waiting for the worker, oldest first: {page_id, key, request, note}."""
        saved = self._load()
        db_id, _ = self._database(saved)  # adds the request columns the first time
        body = {"page_size": 100, "filter": {"property": "Request status", "select": {"equals": "queued"}},
                "sorts": [{"timestamp": "last_edited_time", "direction": "ascending"}]}
        result = self.api("POST", f"/databases/{db_id}/query", body)
        if isinstance(result, NotFound):
            raise ValueError("the Notion database no longer exists")
        out = []
        for page in result.get("results") or []:
            if not isinstance(page, dict):
                continue
            props = page.get("properties") if isinstance(page.get("properties"), dict) else {}
            request, key = _read_select(props.get("Request")), read_text(props.get("Key"))
            if isinstance(page.get("id"), str) and key and request in REQUESTS:
                out.append({"page_id": page["id"], "key": key, "request": request,
                            "note": read_text(props.get("Request note"))[:300]})
        return out

    def answer(self, page_id: str, status: str, result: str = "", upload_id: str | None = None) -> None:
        """Write a request's status and result to its row."""
        if status not in REQUEST_STATUSES:
            raise ValueError(f"status must be one of {list(REQUEST_STATUSES)}")
        props = {"Request status": _select(status), "Request result": _text(result)}
        if upload_id:
            props["CV file"] = {"files": [{"type": "file_upload", "file_upload": {"id": upload_id},
                                           "name": "cv.pdf"}]}
        self.api("PATCH", f"/pages/{page_id}", {"properties": props})

    def request(self, key: str, request: str, note: str = "") -> dict:
        """Queue work for the worker on a job's row (the hosted dashboard's buttons)."""
        if request not in REQUESTS:
            raise ValueError(f"request must be one of {list(REQUESTS)}")
        if not isinstance(note, str) or len(note) > 300:
            raise ValueError("a note is text of at most 300 characters")
        saved = self._load()
        db_id, _ = self._database(saved)
        found = self.api("POST", f"/databases/{db_id}/query",
                         {"page_size": 2, "filter": {"property": "Key", "rich_text": {"equals": key}}})
        pages = [p for p in (found.get("results") or []) if isinstance(p, dict)] if isinstance(found, dict) else []
        if not pages:
            raise LookupError("no such lead in Notion")
        props = pages[0].get("properties") or {}
        if _read_select(props.get("Request status")) in ("queued", "running"):
            raise ValueError("this lead already has a request waiting; it runs at the worker's next check")
        self.api("PATCH", f"/pages/{pages[0]['id']}", {"properties": {
            "Request": _select(request), "Request note": _text(note.strip()), "Request status": _select("queued"),
            "Request result": _text("")}})
        return {"key": key, "request": request, "request_status": "queued"}

    def decide(self, key: str, decision) -> dict:
        """Write a decision straight to a job's row, found by its Key (no local file needed)."""
        if decision is not None and decision not in DECISIONS:
            raise ValueError("decision must be shortlist, skip or null")
        saved = self._load()
        db_id, _ = self._database(saved)
        found = self.api("POST", f"/databases/{db_id}/query",
                         {"page_size": 2, "filter": {"property": "Key", "rich_text": {"equals": key}}})
        pages = [p for p in (found.get("results") or []) if isinstance(p, dict)] if isinstance(found, dict) else []
        if not pages:
            raise LookupError("no such lead in Notion")
        self.api("PATCH", f"/pages/{pages[0]['id']}", {"properties": {"Decision": _select(decision)}})
        return {"key": key, "user_decision": decision}

    def upload(self, path: Path) -> str:
        """Upload a PDF (20 MB at most) to Notion; returns the upload id for answer()."""
        data = Path(path).read_bytes()
        if len(data) > MAX_BYTES:
            raise ValueError("the file is larger than Notion takes in one upload")
        made = self.api("POST", "/file_uploads", {"filename": Path(path).name, "content_type": "application/pdf"})
        if isinstance(made, NotFound) or not isinstance(made.get("id"), str):
            raise NotionError("Notion made no file upload")
        self.api.send_file(made["id"], Path(path).name, data, "application/pdf")
        return made["id"]

    def set_decision(self, key: str, decision) -> bool:
        """Write one decision to its row now. False when the job has no row yet (the next sync adds it)."""
        if decision is not None and decision not in DECISIONS:
            raise ValueError("decision must be shortlist, skip or None")
        saved = self._load()
        last = (saved.get("rows") or {}).get(key)
        if not isinstance(last, dict) or not isinstance(last.get("page_id"), str):
            return False
        result = self.api("PATCH", f"/pages/{last['page_id']}", {"properties": {"Decision": _select(decision)}})
        if isinstance(result, NotFound):
            return False
        # The row now differs from the hash: the next sync writes it whole, and doesn't pull this back.
        last["decision"] = decision
        last.pop("hash", None)
        _write_json(self.sync_state, saved)
        return True

    def sync(self) -> dict:
        """Pull decisions made in Notion, then push new and changed jobs.

        A row Notion refuses is counted under "failed" and tried again next time; the
        rest still sync. Raises ValueError or NotionError when nothing can sync.
        """
        saved = self._load()
        db_id, can_pull = self._database(saved)
        known = saved.setdefault("rows", {})
        by_key = {}
        for page in self._pages(db_id):
            key = read_text((page.get("properties") or {}).get("Key"))
            if key:
                by_key.setdefault(key, page)
        if not can_pull:
            # The Decision column was missing (and is now added, empty): push every row
            # again with its local decision rather than read the empty column as cleared.
            for last in known.values():
                if isinstance(last, dict):
                    last.pop("hash", None)
                    last["decision"] = None
        _, seen = _load_seen(self.state)
        report = {"created": 0, "updated": 0, "unchanged": 0, "decisions_pulled": 0, "failed": 0, "errors": []}
        pulled = {}
        try:
            for key, entry in seen.items():
                self._sync_one(db_id, key, entry, by_key.get(key), known, can_pull, pulled, report)
        finally:
            # Whatever stopped the loop, keep what was done: pulled decisions and pushed rows.
            if pulled:
                # Read the file again, so a decision made in the dashboard during the sync stays.
                doc, fresh = _load_seen(self.state)
                for key, decision in pulled.items():
                    if key in fresh:
                        _set_decision(fresh[key], decision)
                save_state(self.state, doc)
            saved["last_sync"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            _write_json(self.sync_state, saved)
        return report

    def _sync_one(self, db_id, key, entry, page, known, can_pull, pulled, report) -> None:
        last = known.get(key, {})
        # A row already in Notion keeps syncing after it fails your filters, so its verdict updates.
        if entry.get("filter_verdict") == "fail" and not self.include_failed and page is None:
            return
        if page is not None and can_pull:
            remote = _read_select((page.get("properties") or {}).get("Decision"))
            if remote != last.get("decision") and (remote in DECISIONS or remote is None):
                pulled[key] = remote
                _set_decision(entry, remote)
                # Recorded now, so a row that then fails to write doesn't pull it again over a later local change.
                known.setdefault(key, {})["decision"] = remote
                report["decisions_pulled"] += 1
        props = properties(key, entry)
        digest = _digest(props)
        if page is not None and digest == last.get("hash"):
            report["unchanged"] += 1
            return
        try:
            if page is None:
                result = self._write("POST", "/pages", {"parent": {"database_id": db_id}, "properties": props})
                if isinstance(result, NotFound):
                    raise ValueError("the Notion database no longer exists")
            else:
                result = self._write("PATCH", f"/pages/{page['id']}", {"properties": props})
                if isinstance(result, NotFound):  # deleted since the query: made again next sync
                    known.pop(key, None)
                    raise NotionError("its row was deleted in Notion meanwhile", 404)
            if not isinstance(result.get("id"), str):
                raise NotionError("Notion's reply had no page id")
        except NotionError as exc:
            if exc.status not in ROW_ERRORS:
                raise  # Notion is out of reach or the token was refused: stop, don't try every row
            report["failed"] += 1
            if len(report["errors"]) < 5:
                report["errors"].append(f"{key[:80]}: {exc}")
            return
        report["created" if page is None else "updated"] += 1
        known[key] = {"page_id": result["id"], "hash": digest,
                      "decision": entry.get("user_decision") if entry.get("user_decision") in DECISIONS else None}


def _digest(props: dict) -> str:
    return hashlib.sha256(json.dumps(props, sort_keys=True).encode("utf-8")).hexdigest()


def _set_decision(entry: dict, decision) -> None:
    if decision:
        entry["user_decision"] = decision
        entry["user_decision_date"] = datetime.now(timezone.utc).date().isoformat()
    else:
        entry.pop("user_decision", None)
        entry.pop("user_decision_date", None)


def _load_seen(path: Path) -> tuple[dict, dict]:
    """seen_jobs.json, or an empty one before the first scrape. Raises ValueError."""
    if not path.exists():
        return {"seen": {}}, {}
    try:
        return load_state(path)
    except SystemExit as exc:  # load_state exits on a broken file; a sync reports it instead
        raise ValueError(str(exc.code)) from None


# --------------------------------------------------------------------------- CLI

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
    s = sub.add_parser("setup", help="create the database under a page shared with your integration")
    s.add_argument("--parent", required=True, help="the page's link (Share > Copy link) or id")
    y = sub.add_parser("sync", help="pull decisions, push new and changed jobs")
    y.add_argument("--include-failed", action="store_true", help="also sync jobs your filters failed")
    sub.add_parser("status", help="show the database and the last sync")
    args = parser.parse_args(argv)
    try:
        if args.command == "status":
            print(json.dumps({k: v for k, v in NotionStore(None)._load().items() if k != "rows"}))
            return 0
        token = find_token()
        if not token:
            raise ValueError(f"no Notion token: {TOKEN_HELP}")
        store = NotionStore(NotionApi(token), include_failed=getattr(args, "include_failed", False))
        if args.command == "setup":
            db = store.setup(args.parent)
            print(f"Created the {DATABASE_TITLE} database: {db.get('url') or db['id']}")
            return 0
        import pipeline  # here, not at the top: pipeline imports this module
        try:
            with pipeline.RunLock(pipeline.LOCK):  # a sync may write decisions into seen_jobs.json
                print(json.dumps(store.sync()))
        except pipeline.Busy as exc:
            raise ValueError(f"{exc}; try again when it ends") from None
        return 0
    except (ValueError, NotionError, OSError) as exc:
        print(f"notion_store: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
