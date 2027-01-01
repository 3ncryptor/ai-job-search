#!/usr/bin/env python3
"""make deploy: pick where the worker runs, and get the steps that are yours to do.

Four ways to run the worker (tools/worker.py), all sharing your Notion database:

  1. laptop   make up / make down on demand, or make up ALWAYS=1 as a service
  2. github   a scheduled GitHub Action in a private copy of this repository
  3. vps      a small always-on server, with the worker as a systemd service
  4. claude   a Claude Code cloud environment, on a schedule

and the hosted dashboard: vercel, the same screens on Vercel, reading and writing Notion only.

For the laptop this starts the worker after asking how often it checks. For the rest it
writes nothing and sets no secret: it prints the exact steps, with your own values filled
in, because a sign-in, a token or a server is yours to hand over. Each mode's idle worker is
one small Python process (about 30 MB); where the platform can cap memory, the steps do.

Usage:
  python3 tools/deploy.py [laptop|github|vps|claude|vercel] [--interval MIN] [--always]

Stdlib only.
"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import worker  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
MODES = {"laptop": "your laptop, on demand or as a service",
         "github": "a scheduled GitHub Action (private repository)",
         "vps": "an always-on server (VPS) with systemd",
         "claude": "a Claude Code cloud environment on a schedule",
         "vercel": "the hosted dashboard on Vercel, behind a password"}
# Where the worker connects; a cloud environment's network settings must allow these.
HOSTS = ["api.notion.com", "himalayas.app", "boards-api.greenhouse.io", "api.lever.co", "api.ashbyhq.com",
         "www.linkedin.com", "registry.npmjs.org", "pypi.org", "files.pythonhosted.org", "bun.sh"]


def _database_id() -> str:
    try:
        return json.loads((ROOT / "job_scraper" / "notion_store.json").read_text(encoding="utf-8"))["database_id"]
    except (OSError, ValueError, KeyError, TypeError):
        return "<run python3 tools/notion_store.py setup first>"


def _repo(run=subprocess.run) -> str:
    try:
        done = run(["git", "remote", "get-url", "origin"], capture_output=True, text=True, cwd=str(ROOT), timeout=10)
        url = done.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        url = ""
    name = url.rstrip("/").removesuffix(".git").replace(":", "/").split("/")[-2:]
    return "/".join(name) if len(name) == 2 and all(name) else "<you>/<repo>"


def notion_steps() -> list:
    return ["Notion, once for every mode: put NOTION_TOKEN=... in .env (NOTION_STORE.md), run "
            "`python3 tools/notion_store.py setup --parent <page link>`, and set notion.enabled to true on the "
            "dashboard's Search page, so every run shares one database."]


def laptop_steps(interval: int, always: bool) -> list:
    return notion_steps() + [
        f"The worker checks Notion every {interval} minutes (change it with make up INTERVAL=30, or on the "
        "Search page). make now runs one check straight away; make now SEARCH=1 runs the search too.",
        "make down stops it" + (" and removes the service." if always else "."),
        "Idle it is one Python process of about 30 MB. macOS can't cap a LaunchAgent's memory, so the worker "
        "restarts itself past worker.max_memory_mb (256 by default)." if always else
        "Idle it is one Python process of about 30 MB, and it stops when you run make down.",
    ]


def github_steps(repo: str, db: str) -> list:
    return notion_steps() + [
        f"1. Use a private copy, not {repo} if it's public: anyone can read a public repository's run logs and "
        "files, and the worker refuses to run there. For example: "
        "`gh repo create <you>/job-search-private --private --source . --push`.",
        "2. Make a Claude token with your plan (it counts against your plan's limits): `claude setup-token`, "
        "then `gh secret set CLAUDE_CODE_OAUTH_TOKEN --repo <you>/job-search-private` and paste it.",
        "3. `gh secret set NOTION_TOKEN --repo <you>/job-search-private` (paste it), and "
        f"`gh secret set NOTION_DATABASE_ID --repo <you>/job-search-private --body {db}`.",
        "4. `gh secret set PERSONA_JSON --repo <you>/job-search-private < persona.json`; the same way, if you "
        "have them: PIPELINE_SETTINGS_JSON, JOB_FILTERS_JSON, FIT_PROFILE_JSON, JOB_WATCHLIST_JSON, "
        "PROJECT_MEMORY_JSON.",
        "5. It runs daily at 09:00 India time (GitHub can start it late) and on demand: "
        "`gh workflow run worker.yml --repo <you>/job-search-private -f search=true`.",
        "Limits: a run may take up to 2 hours; GitHub pauses a schedule after 60 days with no commits in a "
        "repository; some job sites block GitHub's servers; each run starts with no memory of the last, so "
        "Claude may read the same postings again (reading.max_per_run caps it). The runner is thrown away "
        "after each run, so nothing stays running.",
    ]


def vps_steps(repo: str, db: str, interval: int) -> list:
    return notion_steps() + [
        "1. A small Linux server: Oracle Cloud's Always Free tier (asks for a card, and may reclaim a machine "
        "left idle) or Google Cloud's free e2-micro (slow, but enough for this worker). Any 1 GB VPS works.",
        "2. On it: `sudo apt install -y python3 python3-pip git make nodejs npm unzip`, "
        "`curl -LsSf https://astral.sh/uv/install.sh | sh`, `curl -fsSL https://bun.sh/install | bash`, "
        "`pip install --user typst`, `npm install -g @anthropic-ai/claude-code`.",
        "3. `git clone` your private copy, then `make setup` and copy your persona.json, job_filters.json, "
        "fit_profile.json and pipeline_settings.json over (scp).",
        f"4. Put in .env: NOTION_TOKEN=..., NOTION_DATABASE_ID={db}, and CLAUDE_CODE_OAUTH_TOKEN=... from "
        "`claude setup-token` on your laptop (or sign in with `claude` on the server).",
        "5. `loginctl enable-linger $USER` so the service runs while you're logged out, then "
        f"`make up ALWAYS=1 INTERVAL={interval}`. systemd caps it at 256 MB (MemoryMax) and half a CPU.",
        "6. `make test-mac` on the server checks the job sources, Claude and Notion from there; "
        "`journalctl --user -u ai-job-search-worker -f` shows what it does.",
    ]


def claude_steps(repo: str, db: str) -> list:
    return notion_steps() + [
        "1. At claude.ai/code, add an environment for your private copy of the repository.",
        "2. Set its setup script to `bash deploy/claude-cloud-setup.sh`.",
        f"3. Give it environment variables: NOTION_TOKEN, NOTION_DATABASE_ID={db}, PERSONA_JSON (the whole "
        "file), and if you have them PIPELINE_SETTINGS_JSON, JOB_FILTERS_JSON, FIT_PROFILE_JSON. It runs on your "
        "Claude plan, so no Claude token is needed.",
        "4. In its network settings, allow: " + ", ".join(HOSTS) + ". Job sites it can't reach are skipped.",
        "5. Add a scheduled task in that environment with the prompt: \"Run `make now` in the repository and "
        "reply with its summary. Don't change any file or send anything.\"",
        "Limits: it isn't always on, a run starts a fresh machine and stops after, and the schedule can start "
        "late. Good for a daily search; a CV you queue waits for the next run.",
    ]


def vercel_steps(db: str) -> list:
    return [
        "The hosted dashboard reads and writes only Notion; a worker (any of the four modes) does the slow work.",
        "1. `npm install -g vercel`, then `vercel login` (your Vercel account; the free Hobby plan is enough).",
        "2. `cd vercel && vercel link` once, to make the project. Its root is the vercel/ folder, so nothing "
        "else of the repository is uploaded.",
        "3. Set its secrets, each with `vercel env add <NAME> production` (paste the value when asked): "
        f"NOTION_TOKEN, NOTION_DATABASE_ID ({db}), DASHBOARD_PASSWORD (12 characters or more) and SESSION_SECRET "
        "(`python3 -c \"import secrets; print(secrets.token_urlsafe(48))\"`).",
        "4. `make vercel` copies the code into vercel/ and deploys it. Open the address it prints and sign in.",
        "5. Install it on your phone from the browser's Share menu (Add to Home Screen). Settings pages stay "
        "on your laptop's dashboard; Shortlist, Skip and the CV and outreach buttons work hosted.",
    ]


def steps(mode: str, interval: int = 15, always: bool = False, repo: str | None = None, db: str | None = None):
    repo, db = repo or _repo(), db or _database_id()
    return {"laptop": lambda: laptop_steps(interval, always), "github": lambda: github_steps(repo, db),
            "vps": lambda: vps_steps(repo, db, interval), "claude": lambda: claude_steps(repo, db),
            "vercel": lambda: vercel_steps(db)}[mode]()


def ask(prompt: str, default: str, read=input) -> str:
    try:
        answer = read(f"{prompt} [{default}]: ").strip()
    except EOFError:
        answer = ""
    return answer or default


def main(argv=None, read=input, up=worker.up) -> int:
    parser = argparse.ArgumentParser(description="Pick where the worker runs, and get your steps.")
    parser.add_argument("mode", nargs="?", choices=sorted(MODES))
    parser.add_argument("--interval", type=int, help="minutes between checks (5 to 240)")
    parser.add_argument("--always", action="store_true", help="laptop: install it as a service")
    args = parser.parse_args(argv)
    mode = args.mode
    if not mode:
        names = list(MODES)
        print("Where should the worker run?")
        for i, name in enumerate(names, 1):
            print(f"  {i}. {name:<7} {MODES[name]}")
        pick = ask(f"Pick 1-{len(names)}", "1", read)
        mode = names[int(pick) - 1] if pick.isdigit() and 1 <= int(pick) <= len(names) else pick
        if mode not in MODES:
            print(f"error: {pick!r} isn't one of 1-{len(names)}", file=sys.stderr)
            return 1
    interval = args.interval
    if interval is None and mode in ("laptop", "vps"):
        default = str(worker.worker_settings()["poll_minutes"])
        answer = ask("How often should the worker check for new jobs, in minutes (5 to 240)", default, read)
        interval = int(answer) if answer.isdigit() else None
        if interval is None or not 5 <= interval <= 240:
            print("error: give a whole number of minutes from 5 to 240", file=sys.stderr)
            return 1
    interval = interval or worker.worker_settings()["poll_minutes"]
    always = args.always
    if mode == "laptop" and not argv and not always:
        always = ask("Keep it running after a restart (a background service)? y/n", "n", read).lower().startswith("y")
    if mode == "laptop":
        try:
            print(up(interval, always))
        except (ValueError, OSError, subprocess.CalledProcessError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
    print()
    print(f"Steps for {MODES[mode]}:")
    for step in steps(mode, interval, always):
        print(f"- {step}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
