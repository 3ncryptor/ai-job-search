#!/usr/bin/env python3
"""The background worker: runs the search on a schedule and the jobs the dashboard queues.

The hosted dashboard (Vercel) only reads and writes Notion, so anything slow happens here:
a job's Notion row asks for work in its Request column (Build CV, Draft cold email, Ask for
a referral), and the worker answers in Request status, Request result and, for a CV, CV file.
Notion is the only thing the two share.

Each check ("tick"):
  1. runs the search (tools/pipeline.py run) when worker.pipeline_every_hours have passed
     since the last one; the run pushes new jobs to Notion when notion.enabled is on;
  2. takes each queued request from Notion, one at a time, and answers it;
  3. syncs with Notion when it did any work.

Between ticks it sleeps worker.poll_minutes (15 by default; pipeline_settings.json or the
dashboard's Search page). It is one small Python process with no browser: the modules a job
needs are imported only when a job runs, and Claude Code runs only while a job does. After a
tick whose memory went past worker.max_memory_mb it exits, and a service starts it again fresh.

Where it runs (make deploy explains each):
  laptop   make up / make down, like docker compose; make up ALWAYS=1 installs it as a
           launchd (macOS) or systemd --user (Linux) service that starts after a restart
  VPS      the same systemd service, with a hard memory cap (MemoryMax)
  GitHub   a scheduled workflow that runs `worker.py once` and exits
  Claude   a Claude Code cloud environment on a schedule, running `worker.py once`

Usage:
  python3 tools/worker.py once [--search]      # one tick now (make now); --search runs the search too
  python3 tools/worker.py run                  # tick, sleep, repeat
  python3 tools/worker.py up [--interval MIN] [--always]
  python3 tools/worker.py down
  python3 tools/worker.py status
  python3 tools/worker.py service {launchd,systemd}   # print the service file
  python3 tools/worker.py files-from-env       # on an empty runner: settings files from secrets

Stdlib only. Nothing is sent, applied to or emailed: drafts stay drafts.
"""

import argparse
import json
import os
import platform
import signal
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parent.parent
SETTINGS = ROOT / "pipeline_settings.json"
STATE = ROOT / "job_scraper" / "worker_state.json"
PID = ROOT / "job_scraper" / "worker.pid"
LOG = ROOT / "job_scraper" / "worker.log"
LABEL = "com.ai-job-search.worker"
DEFAULTS = {"poll_minutes": 15, "pipeline_every_hours": 24, "max_memory_mb": 256}
MAX_REQUESTS_PER_TICK = 10
RESULT_LIMIT = 1900  # Notion takes 2000 characters in one text run


# --------------------------------------------------------------------------- settings and state

def worker_settings(path: Path = SETTINGS) -> dict:
    """The worker block of pipeline_settings.json over its defaults (no other module needed)."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        doc = {}
    given = doc.get("worker") if isinstance(doc.get("worker"), dict) else {}
    out = dict(DEFAULTS)
    for key, (low, high) in {"poll_minutes": (5, 240), "pipeline_every_hours": (1, 168),
                             "max_memory_mb": (64, 2048)}.items():
        value = given.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and low <= value <= high:
            out[key] = value
    return out


def save_interval(minutes: int, path: Path = SETTINGS) -> None:
    """Keep the interval you chose in pipeline_settings.json, checked like any setting there."""
    import pipeline
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc.setdefault("worker", {})["poll_minutes"] = minutes
    pipeline.validate_settings(pipeline._merge(pipeline.DEFAULT_SETTINGS, doc))
    pipeline._write_json(path, doc)


def _load_state(path: Path = STATE) -> dict:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def _save_state(doc: dict, path: Path = STATE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def pipeline_due(state: dict, every_hours: int, now: datetime) -> bool:
    try:
        last = datetime.fromisoformat(state["last_pipeline"])
    except (KeyError, TypeError, ValueError):
        return True
    return now - last >= timedelta(hours=every_hours)


def memory_mb() -> float:
    """This process's peak resident memory in MB."""
    import resource
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / (1024 * 1024) if platform.system() == "Darwin" else peak / 1024  # bytes on macOS, KB on Linux


# --------------------------------------------------------------------------- one request

def _claude(step: str):
    import functools
    import pipeline
    return functools.partial(pipeline.ask_claude, step=step)


def build_cv(key: str, store, settings: dict) -> tuple[str, str | None]:
    """Build the lead's CV (reworded by Claude when tailoring is on); upload the PDF to its row."""
    import persona_cv
    claude = settings.get("tailoring", {}).get("enabled")
    report = persona_cv.build(key, ask_model=_claude("tailoring") if claude else None, settings=settings)
    layout = report.get("layout") or {}
    text = f"CV built: {report.get('pages')} page, with {', '.join(report.get('projects') or [])}."
    if layout.get("ok") is False:
        text += " Layout problems: " + "; ".join(str(p.get("why", p)) for p in layout.get("problems", [])[:3])
    upload = None
    pdf = report.get("files", {}).get("pdf")
    if pdf and Path(pdf).exists() and store is not None:
        upload = store.upload(Path(pdf))
    return text, upload


def draft_message(key: str, kind: str, note: str, settings: dict) -> str:
    """A cold email or a referral ask, checked as on the dashboard; its text goes back to the row."""
    import outreach_draft
    contact = {"name": note} if kind == "referral" and note else None
    item = outreach_draft.draft(key, kind, contact=contact, settings=settings)
    c = item.get("contact") or {}
    head = [f"To: {c.get('name') or ''} {('<' + c['email'] + '>') if c.get('email') else '(no published address)'}",
            f"Found on: {c['source']}" if c.get("source") else "", f"Subject: {item.get('subject') or ''}"]
    return "\n".join(h for h in head if h) + "\n\n" + (item.get("body") or "") + "\n\nA draft: nothing was sent."


def handle(request: dict, store, settings: dict) -> tuple[str, str, str | None]:
    """(status, result, upload id) for one queued request. Never raises for a job's own failure."""
    try:
        if request["request"] == "Build CV":
            text, upload = build_cv(request["key"], store, settings)
            return "done", text, upload
        kind = "cold" if request["request"] == "Draft cold email" else "referral"
        return "done", draft_message(request["key"], kind, request.get("note") or "", settings), None
    except (LookupError, ValueError, RuntimeError, OSError) as exc:
        return "failed", str(exc).strip("'")[:RESULT_LIMIT], None


FROM_ROW = ("title", "company", "url", "location", "salary", "posted_date", "first_seen", "deadline", "status",
            "filter_verdict", "remote_label", "fit", "fit_score", "fit_basis", "rank_score", "rank_verdict",
            "user_decision", "portal")


def hydrate(store, keys, state_path: Path | None = None) -> int:
    """Add the requested jobs this machine has never seen, from their Notion rows.

    A fresh GitHub or Claude cloud runner starts with no seen_jobs.json, but a CV or a draft
    needs the job's entry. Returns how many were added."""
    import notion_store
    from rank_state import STATE as SEEN, save_state
    path = state_path or SEEN
    doc, seen = notion_store._load_seen(path)
    missing = [k for k in keys if k not in seen]
    if not missing:
        return 0
    jobs, added = store.view(), 0
    for key in missing:
        job = jobs.get(key)
        if not isinstance(job, dict):
            continue
        entry = {f: job[f] for f in FROM_ROW if job.get(f) not in (None, "", [])}
        entry["key"] = key
        entry["fit_skills_found"] = list(job.get("fit_matched") or []) + list(job.get("fit_missing") or [])
        seen[key] = entry
        added += 1
    if added:
        doc["seen"] = seen
        save_state(path, doc)
    return added


# --------------------------------------------------------------------------- one tick

def tick(now: datetime | None = None, *, settings_path: Path = SETTINGS, state_path: Path = STATE,
         make_store=None, run_pipeline=None, handler=handle, search: bool = False) -> dict:
    """One pass: the search when due (or asked for with `search`), then the queued requests."""
    now = now or datetime.now(timezone.utc)
    report = {"at": now.isoformat(timespec="seconds"), "pipeline": None, "requests": 0, "failed": 0, "errors": []}
    cfg = worker_settings(settings_path)
    state = _load_state(state_path)
    if search or pipeline_due(state, cfg["pipeline_every_hours"], now):
        try:
            if run_pipeline is None:
                import pipeline
                summary = pipeline.run(pipeline.Paths())
            else:
                summary = run_pipeline()
            report["pipeline"] = {k: summary.get(k) for k in ("candidates", "added") if k in summary}
            state["last_pipeline"] = now.isoformat(timespec="seconds")
        except Exception as exc:  # one failed search mustn't stop the queue; reported and tried next tick
            report["errors"].append(f"search: {str(exc)[:200]}")
    store = None
    try:
        store = make_store() if make_store else _store()
    except ValueError as exc:
        report["errors"].append(f"notion: {exc}")
    if store is not None:
        try:
            requests = store.queued()[:MAX_REQUESTS_PER_TICK]
        except Exception as exc:  # Notion down or the token refused: try again next tick
            requests = []
            report["errors"].append(f"notion: {str(exc)[:200]}")
        settings = _settings() if requests else {}
        if requests:
            try:
                hydrate(store, [r["key"] for r in requests])
            except Exception as exc:  # each request still runs, and says why if its job is missing
                report["errors"].append(f"notion rows: {str(exc)[:200]}")
        for request in requests:
            store.answer(request["page_id"], "running")
            status, result, upload = handler(request, store, settings)
            store.answer(request["page_id"], status, result[:RESULT_LIMIT], upload)
            report["requests"] += 1
            report["failed"] += status == "failed"
        if requests:
            try:
                store.sync()
            except Exception as exc:
                report["errors"].append(f"notion sync: {str(exc)[:200]}")
    state["last_tick"] = report["at"]
    _save_state(state, state_path)
    return report


def _settings() -> dict:
    import pipeline
    return pipeline.load_settings(pipeline.SETTINGS)


def _store():
    """The Notion store, or None when Notion isn't set up (the worker still runs the search)."""
    import notion_store
    token = notion_store.find_token()
    if not token:
        return None
    store = notion_store.NotionStore(notion_store.NotionApi(token))
    if not store._load().get("database_id"):
        db = os.environ.get("NOTION_DATABASE_ID", "").strip() or _dotenv("NOTION_DATABASE_ID")  # a fresh runner
        if not db:
            raise ValueError("no Notion database yet; run `python3 tools/notion_store.py setup --parent <page>`")
        notion_store._write_json(store.sync_state, {"database_id": db, "rows": {}})
    return store


def _dotenv(name: str, path: Path = ROOT / ".env") -> str:
    """One plain value from .env (NAME=value), for a server where .env isn't loaded into the environment."""
    import re
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return ""
    for line in lines:
        match = re.match(rf"\s*(?:export\s+)?{name}\s*=\s*['\"]?([0-9A-Za-z-]{{20,40}})['\"]?\s*$", line)
        if match:
            return match.group(1)
    return ""


def run_forever(sleep=time.sleep, settings_path: Path = SETTINGS) -> int:
    stop = {"now": False}

    def _stop(*_):
        stop["now"] = True
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    while not stop["now"]:
        report = tick(settings_path=settings_path)
        print(json.dumps(report), flush=True)
        cfg = worker_settings(settings_path)
        if memory_mb() > cfg["max_memory_mb"]:
            print(json.dumps({"exit": f"memory past {cfg['max_memory_mb']} MB; restarting fresh"}), flush=True)
            return 3  # the service starts it again
        slept = 0
        while slept < cfg["poll_minutes"] * 60 and not stop["now"]:
            sleep(5)
            slept += 5
    return 0


# Your settings on a runner that starts empty (GitHub Actions, a Claude cloud environment): each
# is a secret holding the file's JSON. persona.json is required; the rest fall back to defaults.
ENV_FILES = {"PERSONA_JSON": "persona.json", "PIPELINE_SETTINGS_JSON": "pipeline_settings.json",
             "JOB_FILTERS_JSON": "job_filters.json", "FIT_PROFILE_JSON": "fit_profile.json",
             "JOB_WATCHLIST_JSON": "job_watchlist.json", "PROJECT_MEMORY_JSON": "project_memory.json"}


def files_from_env(env=os.environ, root: Path = ROOT) -> list:
    """Write each settings file from its environment variable, never over a file already there.

    Returns the names written. Raises ValueError, naming the variable but never its value."""
    written = []
    for var, name in ENV_FILES.items():
        value = (env.get(var) or "").strip()
        target = root / name
        if not value or target.exists():
            continue
        try:
            doc = json.loads(value)
        except ValueError:
            raise ValueError(f"{var} isn't valid JSON; paste the whole of your {name}") from None
        if not isinstance(doc, dict):
            raise ValueError(f"{var} must hold a JSON object, as {name} does")
        target.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        written.append(name)
    if not (root / "persona.json").exists():
        raise ValueError("PERSONA_JSON is missing: CVs and drafts need your persona")
    return written


# --------------------------------------------------------------------------- up and down

def _python() -> str:
    return sys.executable or "python3"


def launchd_plist(root: Path = ROOT, python: str | None = None) -> str:
    """A LaunchAgent that keeps the worker running at low priority, and after a restart."""
    py, r = escape(python or _python()), escape(str(root))
    log = escape(str(root / "job_scraper" / "worker.log"))
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>{LABEL}</string>
  <key>ProgramArguments</key>
  <array><string>{py}</string><string>tools/worker.py</string><string>run</string></array>
  <key>WorkingDirectory</key><string>{r}</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ProcessType</key><string>Background</string>
  <key>LowPriorityIO</key><true/>
  <key>Nice</key><integer>10</integer>
  <key>ThrottleInterval</key><integer>60</integer>
  <key>StandardOutPath</key><string>{log}</string>
  <key>StandardErrorPath</key><string>{log}</string>
</dict>
</plist>
"""


def systemd_unit(root: Path = ROOT, python: str | None = None, memory_mb_cap: int = 256, user: bool = True) -> str:
    """A systemd service with a hard memory cap: the kernel stops it past MemoryMax.

    Paths are written with forward slashes, since the unit is for a Linux box whichever
    machine printed it."""
    py = python or _python()
    quoted = lambda p: '"' + str(p).replace("\\", "\\\\").replace('"', '\\"') + '"'  # noqa: E731
    return f"""[Unit]
Description=ai-job-search worker (checks Notion for queued jobs, runs the search on a schedule)
After=network-online.target

[Service]
Type=simple
WorkingDirectory={quoted(Path(root).as_posix())}
ExecStart={quoted(py)} tools/worker.py run
EnvironmentFile=-{quoted((Path(root) / '.env').as_posix())}
Restart=always
RestartSec=60
Nice=10
MemoryHigh={int(memory_mb_cap * 0.8)}M
MemoryMax={memory_mb_cap}M
CPUQuota=50%

[Install]
WantedBy={'default.target' if user else 'multi-user.target'}
"""


def _service_path(system: str) -> Path:
    home = Path.home()
    if system == "Darwin":
        return home / "Library" / "LaunchAgents" / f"{LABEL}.plist"
    return home / ".config" / "systemd" / "user" / "ai-job-search-worker.service"


def _running(pid_path: Path = PID) -> int | None:
    try:
        pid = int(pid_path.read_text().strip())
        os.kill(pid, 0)
        return pid
    except (OSError, ValueError):
        return None


def up(interval: int | None = None, always: bool = False, run=subprocess.run, popen=subprocess.Popen,
       system: str | None = None) -> str:
    system = system or platform.system()
    if interval is not None:
        save_interval(interval)
    minutes = worker_settings()["poll_minutes"]
    if always:
        path = _service_path(system)
        path.parent.mkdir(parents=True, exist_ok=True)
        if system == "Darwin":
            path.write_text(launchd_plist(), encoding="utf-8")
            run(["launchctl", "unload", str(path)], capture_output=True)
            run(["launchctl", "load", "-w", str(path)], check=True)
        elif system == "Linux":
            path.write_text(systemd_unit(memory_mb_cap=worker_settings()["max_memory_mb"]), encoding="utf-8")
            run(["systemctl", "--user", "daemon-reload"], check=True)
            run(["systemctl", "--user", "enable", "--now", path.name], check=True)
        else:
            raise ValueError("ALWAYS=1 needs macOS (launchd) or Linux (systemd); run make up instead")
        return f"The worker runs as a service, checking every {minutes} minutes, and starts again after a restart."
    if _running():
        return f"The worker is already running (pid {_running()}); make down stops it."
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as log:
        proc = popen([_python(), str(ROOT / "tools" / "worker.py"), "run"], cwd=str(ROOT), stdout=log,
                     stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
    PID.write_text(str(proc.pid), encoding="utf-8")
    return f"The worker is running (pid {proc.pid}), checking every {minutes} minutes. make down stops it."


def down(run=subprocess.run, system: str | None = None) -> str:
    system = system or platform.system()
    said = []
    path = _service_path(system)
    if path.exists():
        if system == "Darwin":
            run(["launchctl", "unload", "-w", str(path)], capture_output=True)
        else:
            run(["systemctl", "--user", "disable", "--now", path.name], capture_output=True)
        path.unlink()
        said.append("removed the service")
    pid = _running()
    if pid:
        os.kill(pid, signal.SIGTERM)
        said.append(f"stopped pid {pid}")
    PID.unlink(missing_ok=True)
    return "The worker is stopped: " + ", ".join(said) + "." if said else "The worker wasn't running."


def status() -> dict:
    state = _load_state()
    return {"running": _running(), "service": _service_path(platform.system()).exists(),
            "last_tick": state.get("last_tick"), "last_search": state.get("last_pipeline"),
            "checks_every_minutes": worker_settings()["poll_minutes"]}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="The background worker: scheduled search and queued jobs.")
    sub = parser.add_subparsers(dest="command", required=True)
    once = sub.add_parser("once", help="one check now, without waiting for the next one")
    once.add_argument("--search", action="store_true", help="run the search too, even if it isn't due")
    sub.add_parser("run", help="check, sleep, repeat")
    start = sub.add_parser("up", help="start it in the background")
    start.add_argument("--interval", type=int, help="minutes between checks (5 to 240); saved in your settings")
    start.add_argument("--always", action="store_true", help="install it as a service that survives restarts")
    sub.add_parser("down", help="stop it, and remove the service")
    sub.add_parser("status", help="is it running, and when it last checked")
    sub.add_parser("files-from-env", help="write your settings files from secrets, on a runner that starts empty")
    svc = sub.add_parser("service", help="print the service file")
    svc.add_argument("kind", choices=["launchd", "systemd"])
    args = parser.parse_args(argv)
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    try:
        if args.command == "once":
            print(json.dumps(tick(search=args.search), indent=2))
        elif args.command == "run":
            return run_forever()
        elif args.command == "up":
            print(up(args.interval, args.always))
        elif args.command == "down":
            print(down())
        elif args.command == "status":
            print(json.dumps(status(), indent=2))
        elif args.command == "files-from-env":
            print("wrote: " + (", ".join(files_from_env()) or "nothing new"))
        else:
            print(launchd_plist() if args.kind == "launchd" else systemd_unit(
                memory_mb_cap=worker_settings()["max_memory_mb"]), end="")
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
