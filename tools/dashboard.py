#!/usr/bin/env python3
"""A local, interactive dashboard for the job search: one command, no installs.

    python3 tools/dashboard.py            # then open http://127.0.0.1:8765
    python3 tools/dashboard.py --open     # and open it in your browser

What you can do in it:
  Leads         browse what /scrape found (job_scraper/seen_jobs.json) with
                your filters' verdicts, and shortlist or skip each one
  Applications  read your job_search_tracker.csv
  Drafts        read tailored CVs, cover letters and email drafts, and mark
                each approved or rejected
  Filters       change your job_filters.json and re-apply it to stored leads

Everything stays on this computer. The server listens on 127.0.0.1 only, makes
no network requests, never sends email and never submits an application. A
shortlist, skip or approve is a mark in a local file, nothing more:
  shortlist / skip   `user_decision` on the entry in seen_jobs.json
                     (/rank ranks shortlisted jobs first and leaves skipped ones out)
  approve / reject   job_scraper/review_marks.json (gitignored)

Stdlib only (http.server). Static files are in tools/dashboard/.
"""

import argparse
import csv
import json
import os
import re
import secrets
import sys
import tempfile
import threading
import webbrowser
from datetime import date, datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import job_filters  # noqa: E402
from rank_state import save_state  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
STATIC = Path(__file__).resolve().parent / "dashboard"
DEFAULT_PORT = 8765
MAX_BODY = 256 * 1024
DECISIONS = ("shortlist", "skip")
MARKS = ("approved", "rejected")
TRACKER_FIELDS = ["date", "company", "sector", "role", "role_type", "channel", "status", "contact_person",
                  "fit_rating", "notes", "cv_file", "cover_letter_file", "source", "deadline"]

# The only files the Drafts view may list or serve, relative to the repo root.
# The stock examples are templates, not drafts, so they are left out.
DRAFT_PATTERNS = (
    ("cv", re.compile(r"^cv/main_(?!example\.)[\w.\-]+\.(pdf|tex|typ|md|txt)$")),
    ("cover_letter", re.compile(r"^cover_letters/[cC]over_(?!example\.)[\w.\-]+\.(pdf|tex|typ|md|txt)$")),
    ("email", re.compile(r"^drafts/emails/[\w.\-]+\.(md|txt|eml)$")),
)
CONTENT_TYPES = {".pdf": "application/pdf", ".tex": "text/plain; charset=utf-8", ".typ": "text/plain; charset=utf-8",
                 ".md": "text/plain; charset=utf-8", ".txt": "text/plain; charset=utf-8",
                 ".eml": "text/plain; charset=utf-8"}
STATIC_FILES = {"/": ("index.html", "text/html; charset=utf-8"),
                "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                "/app.css": ("app.css", "text/css; charset=utf-8")}
PAGE_CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; "
            "frame-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
# Draft files open only inside the dashboard. Text is also sandboxed; a PDF is
# not, because browsers refuse to render a PDF in a sandboxed frame.
FILE_CSP = "default-src 'none'; frame-ancestors 'self'"
TEXT_CSP = FILE_CSP + "; sandbox"


class Workspace:
    """The files the dashboard reads and writes, rooted at one repo checkout."""

    def __init__(self, root: Path):
        self.root = root.resolve()
        self.state = self.root / "job_scraper" / "seen_jobs.json"
        self.tracker = self.root / "job_search_tracker.csv"
        self.filters = self.root / "job_filters.json"
        self.marks = self.root / "job_scraper" / "review_marks.json"
        self.lock = threading.Lock()

    # -- reading
    def _load_seen(self) -> tuple[dict, dict]:
        if not self.state.is_file():
            return {"seen": {}}, {}
        doc = json.loads(self.state.read_text(encoding="utf-8"))
        seen = doc.get("seen") if isinstance(doc, dict) and "seen" in doc else doc
        if not isinstance(seen, dict):
            raise ValueError("seen_jobs.json holds no job entries")
        return doc, seen

    def leads(self) -> list[dict]:
        _, seen = self._load_seen()
        out = []
        for key, entry in seen.items():
            if not isinstance(entry, dict):
                continue
            facts = entry.get("filter_facts") if isinstance(entry.get("filter_facts"), dict) else {}
            out.append({
                "key": key,
                **{f: entry.get(f) for f in (
                    "title", "company", "url", "location", "status", "fit", "rank_score", "rank_verdict",
                    "deadline", "posted_date", "first_seen", "employment_type", "filter_verdict",
                    "remote_label", "filter_reasons", "strengths", "gaps", "user_decision", "portal")},
                "pay": facts.get("pay"),
                "role_type": facts.get("role_type"),
            })
        return out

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
        return found

    def filters_view(self) -> dict:
        try:
            config = job_filters.load_config(self.filters)
            error = None
        except ValueError as exc:
            config, error = job_filters.DEFAULTS, str(exc)
        return {"file_exists": self.filters.is_file(), "config": config, "error": error,
                "choices": {"role.types": list(job_filters.ROLE_TYPES), "company.stages": list(job_filters.STAGES),
                            "apply.methods": list(job_filters.APPLY_METHODS),
                            "workplace.allow": ["remote", "hybrid", "onsite"],
                            "review_when_unknown": list(job_filters.FILTER_NAMES),
                            "pay.period": list(job_filters.PERIODS), "region.mode": ["open_to_me", "anywhere"]}}

    def snapshot(self) -> dict:
        return {"leads": self.leads(), "applications": self.applications(), "drafts": self.drafts(),
                "filters": self.filters_view(), "today": date.today().isoformat()}

    # -- writing (each one a local file change, nothing else)
    def set_decision(self, key: str, decision) -> dict:
        if decision is not None and decision not in DECISIONS:
            raise ValueError("decision must be shortlist, skip or null")
        with self.lock:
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
        return {"key": key, "user_decision": decision}

    def save_filters(self, config: dict) -> dict:
        if not isinstance(config, dict):
            raise ValueError("filters must be an object")
        merged = job_filters._deep_merge(job_filters.DEFAULTS, config)
        with self.lock:
            job_filters.save_config(self.filters, merged)  # validates first; raises ValueError
            counts = {}
            if self.state.is_file():
                doc, seen = self._load_seen()
                counts = job_filters.rescreen(seen, merged)
                if counts.get("changed"):
                    save_state(self.state, doc)
        return {"saved": True, "rescreen": counts}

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
            self.marks.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=str(self.marks.parent), prefix=".review_marks.", suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(marks, fh, indent=2, ensure_ascii=False)
                    fh.write("\n")
                os.replace(tmp, self.marks)
            except BaseException:
                Path(tmp).unlink(missing_ok=True)
                raise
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


def make_handler(ws: Workspace, token: str, port_ref: dict):
    class Handler(BaseHTTPRequestHandler):
        server_version = "JobSearchDashboard"
        sys_version = ""

        def log_message(self, fmt, *args):  # quiet: no request log in the terminal
            pass

        # -- guards
        def _host_ok(self) -> bool:
            host = (self.headers.get("Host") or "").lower()
            port = port_ref["port"]
            return host in (f"127.0.0.1:{port}", f"localhost:{port}")

        def _origin_ok(self) -> bool:
            origin = self.headers.get("Origin")
            if origin is None:
                return True
            port = port_ref["port"]
            return origin in (f"http://127.0.0.1:{port}", f"http://localhost:{port}")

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
                return self._send(HTTPStatus.OK, body, ctype)
            if path == "/api/state":
                try:
                    return self._json(HTTPStatus.OK, ws.snapshot())
                except (ValueError, OSError, json.JSONDecodeError) as exc:
                    return self._error(HTTPStatus.INTERNAL_SERVER_ERROR, f"could not read your files: {exc}")
            if path.startswith("/files/"):
                target = ws.safe_file(unquote(path[len("/files/"):]))
                if target is None:
                    return self._error(HTTPStatus.NOT_FOUND, "no such draft")
                ctype = CONTENT_TYPES.get(target.suffix.lower(), "text/plain; charset=utf-8")
                csp = FILE_CSP if target.suffix.lower() == ".pdf" else TEXT_CSP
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
                else:
                    return self._error(HTTPStatus.NOT_FOUND, "not found")
            except LookupError as exc:
                return self._error(HTTPStatus.NOT_FOUND, str(exc).strip("'"))
            except (ValueError, UnicodeDecodeError) as exc:
                return self._error(HTTPStatus.BAD_REQUEST, str(exc))
            return self._json(HTTPStatus.OK, result)

    return Handler


def serve(root: Path, port: int, host: str = "127.0.0.1"):
    """Build the server (not started). Returns (server, token)."""
    token = secrets.token_urlsafe(24)
    port_ref = {"port": port}
    server = ThreadingHTTPServer((host, port), make_handler(Workspace(root), token, port_ref))
    port_ref["port"] = server.server_address[1]
    return server, token


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if getattr(stream, "reconfigure", None):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--open", action="store_true", help="open the dashboard in your browser")
    parser.add_argument("--root", type=Path, default=ROOT, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    try:
        server, _ = serve(args.root, args.port)
    except OSError as exc:
        print(f"dashboard: cannot listen on 127.0.0.1:{args.port} ({exc.strerror}); try --port {args.port + 1}",
              file=sys.stderr)
        return 1
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"Job search dashboard: {url}  (local only; Ctrl+C to stop)")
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
