#!/usr/bin/env python3
"""Is this machine ready, and does everything work on it for real?

  setup  what's installed and what's missing, each with the line that installs it
  mac    the checks only your own machine can do, because they need the internet,
         your Claude sign-in or your Notion token:
           1. job sources: a dry run of the pipeline finds postings (nothing stored)
           2. Claude: `claude -p` answers with your sign-in, with the tools the
              pipeline allows it
           3. Notion: your token reads the database the dashboard syncs to
           4. Typst: one-page CVs can be compiled and measured
         With --full, also Claude's web search (as cold emails use it) and one CV
         reworded by Claude for your best passing lead (it writes that lead's CV).

Each check prints PASS, WARN, FAIL or SKIP with what to do next, and the command
exits 1 when any check fails. `make setup` and `make test-mac` run these.

Usage:
  python3 tools/doctor.py setup [--strict]
  python3 tools/doctor.py mac [--full]

Stdlib only. Nothing is sent, applied to or emailed.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

ROOT = Path(__file__).resolve().parent.parent
MIN_PYTHON = (3, 10)
DRY_RUN_TIMEOUT = 900
# The command-line tools setup needs, with the line that installs each on a Mac.
TOOLS = [
    ("uv", True, "brew install uv   (or: curl -LsSf https://astral.sh/uv/install.sh | sh)"),
    ("bun", True, "brew install oven-sh/bun/bun   (or: curl -fsSL https://bun.sh/install | bash)"),
    ("git", True, "xcode-select --install"),
    ("claude", False, "npm install -g @anthropic-ai/claude-code, then run `claude` once to sign in"),
]
FILES = [
    ("pipeline_settings.json", "python3 tools/pipeline.py init", True),
    ("fit_profile.json", "python3 tools/fit_score.py init, then list your skills in it", True),
    ("persona.json", "python3 tools/persona.py init, then python3 tools/persona.py github", False),
    ("project_memory.json", "python3 tools/project_memory.py scan", False),
]


def line(status: str, name: str, detail: str, hint: str = "") -> dict:
    return {"status": status, "name": name, "detail": detail, "hint": hint}


# --------------------------------------------------------------------------- setup

def typst_ready() -> bool:
    import persona_cv
    return persona_cv._typst() is not None


def setup_checks(which=shutil.which, version=sys.version_info, root: Path = ROOT, typst=typst_ready,
                 token=None) -> list:
    out = []
    ok = tuple(version[:2]) >= MIN_PYTHON
    out.append(line("PASS" if ok else "FAIL", "python", f"Python {version[0]}.{version[1]}",
                    "" if ok else "brew install python@3.13"))
    for name, required, hint in TOOLS:
        found = which(name)
        out.append(line("PASS" if found else ("FAIL" if required else "WARN"), name,
                        "found" if found else ("missing" if required else "missing: the Claude steps stay off"),
                        "" if found else hint))
    ready = typst()
    out.append(line("PASS" if ready else "WARN", "typst", "found" if ready else "missing: CVs come as HTML only",
                    "" if ready else "brew install typst   (or: pip install typst)"))
    for name, hint, required in FILES:
        there = (root / name).exists()
        out.append(line("PASS" if there else ("FAIL" if required else "WARN"), name,
                        "there" if there else "not created yet", "" if there else hint))
    if token is None:
        try:
            import notion_store
            token = bool(notion_store.find_token())
        except ValueError:
            token = False
    out.append(line("PASS" if token else "WARN", "NOTION_TOKEN", "set" if token else "not set: Notion sync is off",
                    "" if token else "put NOTION_TOKEN=... in .env (NOTION_STORE.md explains how to get one)"))
    return out


# --------------------------------------------------------------------------- live checks

def check_sources(run=subprocess.run, root: Path = ROOT) -> dict:
    """A dry run of the pipeline: postings found, nothing stored."""
    try:
        done = run([sys.executable, str(root / "tools" / "pipeline.py"), "run", "--dry-run"], capture_output=True,
                   text=True, encoding="utf-8", timeout=DRY_RUN_TIMEOUT, cwd=str(root))
    except subprocess.TimeoutExpired:
        return line("FAIL", "job sources", f"the dry run took longer than {DRY_RUN_TIMEOUT} s")
    try:
        summary = json.loads(done.stdout)
    except (TypeError, json.JSONDecodeError):
        return line("FAIL", "job sources", (done.stderr or done.stdout or "no output").strip()[-300:],
                    "run python3 tools/pipeline.py check")
    found = summary.get("candidates", 0) + summary.get("already_seen", 0)
    errors = summary.get("source_errors") or []
    names = sorted({str(e.get("source")) for e in errors if isinstance(e, dict)})
    detail = f"{found} postings found" + (f"; {len(errors)} source errors ({', '.join(names)})" if errors else "")
    if found and not errors:
        return line("PASS", "job sources", detail)
    if found:
        return line("WARN", "job sources", detail, "the errors are listed by python3 tools/pipeline.py run --dry-run")
    return line("FAIL", "job sources", detail or "nothing found",
                "check your internet connection and the queries in pipeline_settings.json")


def _settings():
    import pipeline
    return pipeline.load_settings(pipeline.SETTINGS)


def check_claude(ask=None, settings=None) -> dict:
    """One prompt through `claude -p`, exactly as the pipeline's reading step runs it."""
    import pipeline
    try:
        settings = _settings() if settings is None else settings
        answer = (ask or pipeline.ask_claude)("Reply with the single word: ready", settings, step="reading")
    except (ValueError, RuntimeError) as exc:
        return line("FAIL", "claude", str(exc)[:300], "run `claude` once in a terminal and sign in")
    if "ready" in answer.lower():
        return line("PASS", "claude", "claude -p answered with your sign-in")
    return line("FAIL", "claude", f"unexpected answer: {answer.strip()[:120]!r}")


def check_web_search(ask=None, settings=None) -> dict:
    import pipeline
    try:
        settings = _settings() if settings is None else settings
        answer = (ask or pipeline.ask_claude)(
            "Search the web for the official website of the Python programming language. "
            "Reply with only its domain.", settings, step="web_search")
    except (ValueError, RuntimeError) as exc:
        return line("FAIL", "claude web search", str(exc)[:300])
    ok = "python.org" in answer.lower()
    return line("PASS" if ok else "FAIL", "claude web search",
                "found python.org" if ok else f"unexpected answer: {answer.strip()[:120]!r}")


def check_claude_cv(build=None, state: Path | None = None) -> dict:
    """One CV reworded by Claude for the best passing lead, layout measured."""
    import functools
    import persona_cv
    import pipeline
    from rank_state import load_state
    seen = load_state(state or persona_cv.STATE)[1]
    leads = sorted((e for e in seen.values() if isinstance(e, dict) and e.get("filter_verdict") == "pass"),
                   key=lambda e: -(e.get("fit_score") or 0))
    if not leads:
        return line("SKIP", "claude CV", "no passing lead yet; run the pipeline first")
    key = leads[0].get("key") or next(k for k, v in seen.items() if v is leads[0])
    try:
        settings = _settings()
        report = (build or persona_cv.build)(key, ask_model=functools.partial(pipeline.ask_claude, step="tailoring"),
                                             settings=settings)
    except (LookupError, ValueError, RuntimeError) as exc:
        return line("FAIL", "claude CV", str(exc)[:300])
    layout = report.get("layout") or {}
    detail = (f"{leads[0].get('company')}: {report.get('pages')} page, "
              f"{report.get('tailoring', {}).get('rejected', 0)} rewrites refused")
    if layout.get("ok") is False:
        return line("FAIL", "claude CV", detail + "; layout: " + "; ".join(
            str(p.get("why", p)) for p in layout.get("problems", [])[:3]))
    return line("PASS", "claude CV", detail)


def check_notion(api=None, token=None, state: dict | None = None) -> dict:
    import notion_store
    try:
        token = token or notion_store.find_token()
    except ValueError as exc:
        return line("FAIL", "notion", str(exc))
    if not token:
        return line("SKIP", "notion", "NOTION_TOKEN isn't set, so Notion sync stays off",
                    "put NOTION_TOKEN=... in .env if you want the dashboard on Notion")
    saved = state if state is not None else notion_store.NotionStore(None)._load()
    db = saved.get("database_id")
    if not db:
        return line("WARN", "notion", "token set, but no database yet",
                    "python3 tools/notion_store.py setup --parent <page shared with your integration>")
    try:
        (api or notion_store.NotionApi(token))("GET", f"/databases/{db}")
    except (notion_store.NotionError, ValueError) as exc:
        return line("FAIL", "notion", f"the database can't be read: {str(exc)[:200]}",
                    "share the database's page with your integration again")
    return line("PASS", "notion", "your token reads the job database")


def check_typst(ready=typst_ready) -> dict:
    ok = ready()
    return line("PASS" if ok else "FAIL", "typst", "one-page CVs compile and are measured" if ok
                else "missing: CVs come as HTML only, with no layout check", "" if ok else "brew install typst")


def mac_checks(full: bool = False) -> list:
    out = [check_sources(), check_claude(), check_notion(), check_typst()]
    if full:
        out += [check_web_search(), check_claude_cv()]
    return out


# --------------------------------------------------------------------------- output

def show(results: list) -> int:
    width = max(len(r["name"]) for r in results)
    for r in results:
        print(f"{r['status']:<5} {r['name']:<{width}}  {r['detail']}")
        if r["hint"]:
            print(f"{'':<5} {'':<{width}}  -> {r['hint']}")
    failed = [r["name"] for r in results if r["status"] == "FAIL"]
    print()
    print(f"{len(failed)} failed: {', '.join(failed)}" if failed else "Everything checked works.")
    return 1 if failed else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Is this machine ready, and does everything work on it?")
    sub = parser.add_subparsers(dest="command", required=True)
    setup = sub.add_parser("setup", help="what's installed and what's missing")
    setup.add_argument("--strict", action="store_true", help="fail only on the tools setup can't go on without")
    mac = sub.add_parser("mac", help="the checks only your own machine can do")
    mac.add_argument("--full", action="store_true", help="also Claude's web search and one Claude-reworded CV")
    args = parser.parse_args(argv)
    if args.command == "setup":
        results = setup_checks()
        if args.strict:  # before setup runs: only the tools count, the files come from setup itself
            names = {"python"} | {name for name, required, _ in TOOLS if required}
            results = [r for r in results if r["name"] in names]
        return show(results)
    return show(mac_checks(args.full))


if __name__ == "__main__":
    sys.exit(main())
