#!/usr/bin/env python3
"""The dashboard's server when it is hosted (Vercel): Notion only, behind a password.

On your laptop, tools/dashboard.py reads and writes your files. Hosted, there are no files:
every lead comes from your Notion database, a Shortlist or Skip is written to its row, and
the slow buttons (Build CV, Draft cold email, Ask for a referral) queue a request on the row
for the worker (tools/worker.py) to answer at its next check. Settings pages stay on your laptop.

Environment (set in Vercel's project settings, never in the repository):
  NOTION_TOKEN, NOTION_DATABASE_ID   the same database the worker uses
  DASHBOARD_PASSWORD                 at least 12 characters; the only way in
  SESSION_SECRET                     at least 32 random characters, to sign the login cookie

Sign-in sets an HttpOnly, Secure, SameSite=Strict cookie for 12 hours. Every /api/ call but
the login needs it, and every write also needs a JSON body from the dashboard's own origin.

Stdlib only. The request handling is plain functions, so tests need no server.
"""

import hashlib
import hmac
import json
import os
import sys
import tempfile
import time
from http import HTTPStatus
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

SESSION_HOURS = 12
COOKIE = "jobsearch_session"
MAX_BODY = 16 * 1024
MIN_PASSWORD = 12
MIN_SECRET = 32


class HttpError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def config_problems(env) -> list:
    """What's missing from the hosted dashboard's environment, by name (never by value)."""
    problems = []
    for name in ("NOTION_TOKEN", "NOTION_DATABASE_ID"):
        if not (env.get(name) or "").strip():
            problems.append(f"{name} isn't set")
    if len(env.get("DASHBOARD_PASSWORD") or "") < MIN_PASSWORD:
        problems.append(f"DASHBOARD_PASSWORD must be at least {MIN_PASSWORD} characters")
    if len(env.get("SESSION_SECRET") or "") < MIN_SECRET:
        problems.append(f"SESSION_SECRET must be at least {MIN_SECRET} characters")
    return problems


def make_session(secret: str, now: float) -> str:
    expires = str(int(now) + SESSION_HOURS * 3600)
    sig = hmac.new(secret.encode(), expires.encode(), hashlib.sha256).hexdigest()
    return f"{expires}.{sig}"


def valid_session(value: str, secret: str, now: float) -> bool:
    expires, _, sig = (value or "").partition(".")
    if not expires.isdigit() or int(expires) < now:
        return False
    good = hmac.new(secret.encode(), expires.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, good)


def _cookie(headers: dict) -> str:
    for part in (headers.get("cookie") or "").split(";"):
        name, _, value = part.strip().partition("=")
        if name == COOKIE:
            return value
    return ""


def _same_origin(headers: dict) -> bool:
    origin, host = headers.get("origin") or "", headers.get("host") or ""
    return bool(host) and urlsplit(origin).netloc == host and urlsplit(origin).scheme == "https"


class Hosted:
    """One hosted dashboard: env is its configuration, make_api makes the Notion client."""

    def __init__(self, env=os.environ, make_api=None, clock=time.time, sleep=time.sleep):
        self.env, self.clock, self.sleep = env, clock, sleep
        self._make_api = make_api

    def _store(self):
        import notion_store
        api = self._make_api() if self._make_api else notion_store.NotionApi(self.env["NOTION_TOKEN"].strip(),
                                                                            timeout=10, attempts=2)
        root = Path(tempfile.gettempdir()) / "jobsearch-hosted"
        (root / "job_scraper").mkdir(parents=True, exist_ok=True)
        sync = root / "job_scraper" / "notion_store.json"
        sync.write_text(json.dumps({"database_id": self.env["NOTION_DATABASE_ID"].strip(), "rows": {}}),
                        encoding="utf-8")
        return root, notion_store.NotionStore(api, state=root / "job_scraper" / "seen_jobs.json", sync_state=sync)

    def state(self) -> dict:
        import dashboard
        root, store = self._store()
        ws = dashboard.Workspace(root, source="notion", make_store=lambda: store)
        snap = ws.snapshot(fresh=True)
        for lead in snap["leads"]:
            lead["only_in_notion"] = False  # hosted, a decision goes straight to its Notion row
        snap["hosted"] = True
        return snap

    def handle(self, method: str, path: str, headers: dict, body: bytes) -> tuple[int, dict, bytes]:
        """(status, extra headers, JSON body) for one request. Never raises."""
        headers = {k.lower(): v for k, v in headers.items()}
        try:
            problems = config_problems(self.env)
            if problems:
                raise HttpError(HTTPStatus.SERVICE_UNAVAILABLE, "the dashboard isn't set up: " + "; ".join(problems))
            if method == "POST":
                if not _same_origin(headers):
                    raise HttpError(HTTPStatus.FORBIDDEN, "requests must come from the dashboard page")
                if not (headers.get("content-type") or "").startswith("application/json"):
                    raise HttpError(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "send JSON")
                if len(body) > MAX_BODY:
                    raise HttpError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "request body too large")
                try:
                    data = json.loads(body.decode("utf-8") or "{}")
                except (UnicodeDecodeError, ValueError):
                    raise HttpError(HTTPStatus.BAD_REQUEST, "send a JSON object") from None
                if not isinstance(data, dict):
                    raise HttpError(HTTPStatus.BAD_REQUEST, "send a JSON object")
                if path == "/api/login":
                    return self._login(data)
                if path == "/api/logout":
                    return HTTPStatus.OK, {"Set-Cookie": f"{COOKIE}=; Path=/; Max-Age=0; HttpOnly; Secure; "
                                                         "SameSite=Strict"}, b'{"ok": true}'
            secret = self.env["SESSION_SECRET"]
            if not valid_session(_cookie(headers), secret, self.clock()):
                raise HttpError(HTTPStatus.UNAUTHORIZED, "sign in first")
            if method == "GET" and path == "/api/state":
                return self._json(self.state())
            if method == "POST" and path == "/api/leads/decision":
                return self._json(self._store()[1].decide(str(data.get("key")), data.get("decision")))
            if method == "POST" and path == "/api/queue":
                note = data.get("note") if isinstance(data.get("note"), str) else ""
                return self._json(self._store()[1].request(str(data.get("key")), data.get("request"), note))
            raise HttpError(HTTPStatus.NOT_FOUND, "not found")
        except HttpError as exc:
            return exc.status, {}, json.dumps({"error": str(exc)}).encode()
        except LookupError as exc:
            return HTTPStatus.NOT_FOUND, {}, json.dumps({"error": str(exc).strip("'")}).encode()
        except ValueError as exc:
            return HTTPStatus.BAD_REQUEST, {}, json.dumps({"error": str(exc)[:300]}).encode()
        except Exception as exc:  # Notion down, or anything else: say so without a traceback
            name = type(exc).__name__
            message = str(exc)[:300] if name == "NotionError" else "something went wrong"
            return HTTPStatus.BAD_GATEWAY, {}, json.dumps({"error": message}).encode()

    def _login(self, data: dict) -> tuple[int, dict, bytes]:
        given = data.get("password") if isinstance(data.get("password"), str) else ""
        if not hmac.compare_digest(given.encode(), self.env["DASHBOARD_PASSWORD"].encode()):
            self.sleep(1.0)  # slows guessing; each guess costs a second
            raise HttpError(HTTPStatus.UNAUTHORIZED, "wrong password")
        session = make_session(self.env["SESSION_SECRET"], self.clock())
        return HTTPStatus.OK, {"Set-Cookie": f"{COOKIE}={session}; Path=/; Max-Age={SESSION_HOURS * 3600}; HttpOnly; "
                                             "Secure; SameSite=Strict"}, b'{"ok": true}'

    @staticmethod
    def _json(result) -> tuple[int, dict, bytes]:
        return HTTPStatus.OK, {}, json.dumps(result, ensure_ascii=False, default=str).encode("utf-8")
