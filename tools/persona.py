#!/usr/bin/env python3
"""Your persona: the facts a tailored CV may use, and nothing else.

persona.json (copied from persona.example.json, gitignored) holds who you are
in your own words: contact links, a summary (and, if you like, one per kind of
role), education, experience, skills, activities, and your projects. A CV built
by tools/persona_cv.py may reorder, select and (with Claude) reword these facts,
but a claim that is not here is refused, so nothing is ever made up.

Projects come only from your public GitHub, so a CV never shows client or
private work you aren't cleared to share:

  python3 tools/persona.py github --user <your GitHub name> [--write]

reads your public repositories from api.github.com (no token needed; set
GITHUB_TOKEN only for a higher rate limit) and merges them into the projects
list. Archived repositories are left out, and a fork comes in hidden (most
forks hold someone else's work): unhide one you built on, such as a fork you
extended. What you wrote on a project (its summary, highlights, dates,
demo link, `hide`) is kept on every refresh; only the GitHub facts (description,
language, topics, stars, last push) are updated. A project added by hand is
refused unless rules.hand_added_projects is true.

Where api.github.com can't be reached directly, save the list another way and
pass it with --repos-json, for example
`gh api users/<name>/repos --paginate > repos.json`.

Usage:
  python3 tools/persona.py init
  python3 tools/persona.py check [--persona PATH]
  python3 tools/persona.py github --user NAME [--repos-json FILE] [--write] [--persona PATH]

Stdlib only. The one network request is the GitHub read above.
"""

import argparse
import http.client
import json
import os
import re
import shutil
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PERSONA = ROOT / "persona.json"
EXAMPLE = ROOT / "persona.example.json"
GITHUB_API = "https://api.github.com"
MAX_BYTES = 4 * 1024 * 1024
MAX_TEXT = 600
MAX_ITEMS = 40
GITHUB_NAME = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")
REPO_URL = re.compile(r"^https://github\.com/([A-Za-z0-9-]{1,39})/([A-Za-z0-9._-]{1,100})/?$")
DEFAULT_RULES = {
    # Your GitHub name: every project must be one of its public repositories.
    "github_user": "",
    # How many projects a tailored CV shows.
    "projects_per_cv": 3,
    # A project that isn't a public GitHub repository of yours (client or private
    # work) is refused unless this is true.
    "hand_added_projects": False,
    "page_limit": 1,
}
# Facts GitHub owns; a refresh replaces these and keeps everything else.
GITHUB_FIELDS = ("description", "language", "topics", "stars", "pushed_at", "homepage", "fork")


# --------------------------------------------------------------------------- validation

def _text(value, where: str, errors: list, limit: int = MAX_TEXT, required: bool = False) -> str:
    if value is None or value == "":
        if required:
            errors.append(f"{where} is required")
        return ""
    if not isinstance(value, str):
        errors.append(f"{where} must be text")
        return ""
    if len(value) > limit:
        errors.append(f"{where} is {len(value)} characters; {limit} at most")
    if "\n" in value.strip():
        errors.append(f"{where} must be one line")
    return value.strip()


def _texts(value, where: str, errors: list, limit: int = MAX_TEXT) -> list:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_ITEMS:
        errors.append(f"{where} must be a list of at most {MAX_ITEMS} items")
        return []
    return [t for i, item in enumerate(value, 1) if (t := _text(item, f"{where} {i}", errors, limit))]


def _url(value, where: str, errors: list) -> str:
    text = _text(value, where, errors, limit=300)
    if text and not re.match(r"^https://[^\s/]+", text):
        errors.append(f"{where} must be an https:// link")
    return text


def validate(doc) -> tuple[dict, list]:
    """The persona with defaults filled in, and a list of problems (empty when it is fine)."""
    errors: list = []
    if not isinstance(doc, dict):
        return {}, ["the persona must be a JSON object"]
    rules = dict(DEFAULT_RULES)
    given = doc.get("rules") or {}
    if not isinstance(given, dict) or set(given) - set(DEFAULT_RULES):
        errors.append(f"rules may set only {sorted(DEFAULT_RULES)}")
        given = {}
    rules.update(given)
    if rules["github_user"] and not GITHUB_NAME.match(str(rules["github_user"])):
        errors.append("rules.github_user is not a GitHub user name")
    for key in ("projects_per_cv", "page_limit"):
        value = rules[key]
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 6:
            errors.append(f"rules.{key} must be a whole number from 1 to 6")
    if not isinstance(rules["hand_added_projects"], bool):
        errors.append("rules.hand_added_projects must be true or false")

    out = {"name": _text(doc.get("name"), "name", errors, 120, required=True),
           "headline": _text(doc.get("headline"), "headline", errors, 200),
           "location": _text(doc.get("location"), "location", errors, 120),
           "summary": _text(doc.get("summary"), "summary", errors, 900),
           "rules": rules}
    contact = doc.get("contact") or {}
    if not isinstance(contact, dict):
        errors.append("contact must be an object")
        contact = {}
    links = []
    for i, link in enumerate(contact.get("links") or [], 1):
        if not isinstance(link, dict):
            errors.append(f"contact link {i} must be an object")
            continue
        links.append({"label": _text(link.get("label"), f"contact link {i} label", errors, 80, required=True),
                      "url": _url(link.get("url"), f"contact link {i} url", errors)})
    out["contact"] = {"email": _text(contact.get("email"), "contact.email", errors, 200),
                      "phone": _text(contact.get("phone"), "contact.phone", errors, 40), "links": links}

    summaries = doc.get("summaries") or {}
    if not isinstance(summaries, dict):
        errors.append("summaries must be an object of role kind -> summary")
        summaries = {}
    out["summaries"] = {str(k): _text(v, f"summaries.{k}", errors, 900) for k, v in summaries.items()}

    def entries(name: str, fields: dict) -> list:
        items = doc.get(name) or []
        if not isinstance(items, list) or len(items) > MAX_ITEMS:
            errors.append(f"{name} must be a list of at most {MAX_ITEMS} entries")
            return []
        result = []
        for i, item in enumerate(items, 1):
            if not isinstance(item, dict):
                errors.append(f"{name} {i} must be an object")
                continue
            entry = {f: _text(item.get(f), f"{name} {i} {f}", errors, 200, required=req) for f, req in fields.items()}
            entry["highlights"] = _texts(item.get("highlights"), f"{name} {i} highlights", errors)
            result.append(entry)
        return result

    out["education"] = entries("education", {"school": True, "place": False, "degree": False, "detail": False,
                                             "dates": False})
    out["experience"] = entries("experience", {"org": True, "place": False, "title": True, "dates": False})
    out["activities"] = entries("activities", {"org": True, "title": False, "dates": False})

    groups = doc.get("skills") or []
    if not isinstance(groups, list):
        errors.append("skills must be a list of groups")
        groups = []
    out["skills"] = []
    for i, group in enumerate(groups, 1):
        if not isinstance(group, dict):
            errors.append(f"skill group {i} must be an object")
            continue
        out["skills"].append({"group": _text(group.get("group"), f"skill group {i} name", errors, 80, required=True),
                              "items": _texts(group.get("items"), f"skill group {i} items", errors, 80)})

    out["projects"] = []
    seen_urls = set()
    user = str(rules["github_user"]).lower()
    for i, project in enumerate(doc.get("projects") or [], 1):
        if not isinstance(project, dict):
            errors.append(f"project {i} must be an object")
            continue
        where = f"project {i}"
        entry = {"name": _text(project.get("name"), f"{where} name", errors, 120, required=True),
                 "url": _url(project.get("url"), f"{where} url", errors),
                 "source": project.get("source", "github"),
                 "description": _text(project.get("description"), f"{where} description", errors),
                 # Your own one-line description; shown instead of GitHub's when set.
                 "summary": _text(project.get("summary"), f"{where} summary", errors),
                 "language": _text(project.get("language"), f"{where} language", errors, 60),
                 "topics": _texts(project.get("topics"), f"{where} topics", errors, 60),
                 "highlights": _texts(project.get("highlights"), f"{where} highlights", errors),
                 "dates": _text(project.get("dates"), f"{where} dates", errors, 80),
                 "demo": _url(project.get("demo"), f"{where} demo", errors),
                 "homepage": _text(project.get("homepage"), f"{where} homepage", errors, 300),
                 "stars": project.get("stars") if isinstance(project.get("stars"), int) else 0,
                 "pushed_at": _text(project.get("pushed_at"), f"{where} pushed_at", errors, 40),
                 "fork": bool(project.get("fork", False)),
                 "hide": bool(project.get("hide", False))}
        if entry["source"] not in ("github", "hand_added"):
            errors.append(f"{where}: source must be github or hand_added")
        elif entry["source"] == "github":
            match = REPO_URL.match(entry["url"] or "")
            if not match:
                errors.append(f"{where}: a GitHub project needs its https://github.com/<user>/<repo> link")
            elif user and match.group(1).lower() != user:
                errors.append(f"{where}: {entry['url']} is not one of {rules['github_user']}'s repositories")
            elif not user:
                errors.append(f"{where}: set rules.github_user so its link can be checked")
        elif not rules["hand_added_projects"]:
            errors.append(f"{where}: only your public GitHub projects may go in a CV "
                          "(set rules.hand_added_projects to true to allow others)")
        key = (entry["url"] or entry["name"]).lower().rstrip("/")
        if key in seen_urls:
            errors.append(f"{where}: listed twice")
        seen_urls.add(key)
        out["projects"].append(entry)
    return out, errors


def load(path: Path | None = None) -> dict:
    """The checked persona. Raises ValueError naming every problem."""
    path = Path(path or PERSONA)
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ValueError(f"no persona at {path}; run `python3 tools/persona.py init` and fill it in") from None
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read {path}: {exc}") from exc
    persona, errors = validate(doc)
    if errors:
        raise ValueError("; ".join(errors))
    return persona


# --------------------------------------------------------------------------- GitHub

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # a moved API path is an error, not a hop elsewhere
        return None


def _get_json(url: str, opener=None, timeout: float = 20):
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
               "User-Agent": "ai-job-search-persona"}
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    opener = opener or urllib.request.build_opener(_NoRedirect).open
    try:
        with opener(request, timeout=timeout) as response:
            raw = response.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise ValueError("GitHub has no such user") from None
        if exc.code in (403, 429):
            raise ValueError("GitHub's rate limit was reached; try again in an hour or set GITHUB_TOKEN") from None
        raise ValueError(f"GitHub answered {exc.code}") from None
    except (OSError, http.client.HTTPException) as exc:
        raise ValueError(f"could not reach GitHub ({type(exc).__name__})") from None
    if len(raw) > MAX_BYTES:
        raise ValueError("GitHub's reply was too large")
    try:
        return json.loads(raw.decode("utf-8"))
    except ValueError:
        raise ValueError("GitHub's reply wasn't JSON") from None


def repo_facts(user: str, batch) -> list[dict]:
    """Project facts from a list of GitHub repository objects: the user's own public ones, not archived."""
    if not isinstance(batch, list):
        raise ValueError("GitHub's reply wasn't a list of repositories")
    found = []
    for repo in batch:
        if not isinstance(repo, dict) or repo.get("archived") or repo.get("private"):
            continue
        url = repo.get("html_url")
        owner = (repo.get("owner") or {}).get("login") if isinstance(repo.get("owner"), dict) else None
        if not isinstance(url, str) or not REPO_URL.match(url) or str(owner).lower() != user.lower():
            continue
        homepage = str(repo.get("homepage") or "")
        found.append({
            "name": str(repo.get("name") or "")[:120],
            "url": url,
            "source": "github",
            "description": " ".join(str(repo.get("description") or "").split())[:MAX_TEXT],
            "language": str(repo.get("language") or "")[:60],
            "topics": [t for t in repo.get("topics") or [] if isinstance(t, str)][:MAX_ITEMS],
            "stars": repo.get("stargazers_count") if isinstance(repo.get("stargazers_count"), int) else 0,
            "pushed_at": str(repo.get("pushed_at") or "")[:40],
            "homepage": homepage[:300] if homepage.startswith("https://") else "",
            "fork": bool(repo.get("fork")),
        })
    return found


def public_repos(user: str, opener=None, max_pages: int = 5) -> list[dict]:
    """The user's own public repositories as project facts, read from api.github.com."""
    if not GITHUB_NAME.match(user or ""):
        raise ValueError(f"{user!r} is not a GitHub user name")
    found = []
    for page in range(1, max_pages + 1):
        batch = _get_json(f"{GITHUB_API}/users/{user}/repos?type=owner&sort=pushed&per_page=100&page={page}",
                          opener)
        found += repo_facts(user, batch)
        if not isinstance(batch, list) or len(batch) < 100:
            break
    return found


def merge_github(doc: dict, repos: list[dict]) -> dict:
    """`doc` with GitHub's facts refreshed and new repositories added; your own fields kept.

    Returns counts. A project whose repository is gone or no longer public is hidden,
    never deleted, so what you wrote on it isn't lost.
    """
    projects = doc.setdefault("projects", [])
    by_url = {p.get("url", "").lower().rstrip("/"): p for p in projects if isinstance(p, dict)}
    fresh = {r["url"].lower().rstrip("/"): r for r in repos}
    counts = {"added": 0, "updated": 0, "hidden": 0}
    for url, repo in fresh.items():
        mine = by_url.get(url)
        if mine is None:
            # A fork is mostly someone else's code until you say it's yours to show.
            projects.append({**repo, "highlights": [], "hide": repo["fork"]})
            counts["added"] += 1
            continue
        before = {f: mine.get(f) for f in GITHUB_FIELDS}
        for field in GITHUB_FIELDS:
            mine[field] = repo[field]
        mine.setdefault("name", repo["name"])
        mine["source"] = "github"
        if before != {f: mine.get(f) for f in GITHUB_FIELDS}:
            counts["updated"] += 1
    for url, mine in by_url.items():
        if mine.get("source", "github") == "github" and url not in fresh and not mine.get("hide"):
            mine["hide"] = True
            counts["hidden"] += 1
    return counts


# --------------------------------------------------------------------------- CLI

def _write_json(path: Path, data) -> None:
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.stem}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _force_utf8_output() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            reconfigure(encoding="utf-8")


def main(argv=None, opener=None) -> int:
    _force_utf8_output()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init", help="copy persona.example.json to persona.json")
    check = sub.add_parser("check", help="check persona.json and say what's wrong")
    check.add_argument("--persona", type=Path, default=None)
    gh = sub.add_parser("github", help="merge your public GitHub repositories into the projects list")
    gh.add_argument("--user", required=True)
    gh.add_argument("--repos-json", type=Path, default=None,
                    help="read the repository list from this file instead of api.github.com")
    gh.add_argument("--write", action="store_true", help="save the result (default: report only)")
    gh.add_argument("--persona", type=Path, default=None)
    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            if PERSONA.exists():
                raise ValueError(f"{PERSONA.name} already exists; edit it instead")
            shutil.copyfile(EXAMPLE, PERSONA)
            print(f"Created {PERSONA.name}. Fill it in with your own facts, then run "
                  "`python3 tools/persona.py github --user <your GitHub name> --write`.")
            return 0
        path = Path(args.persona or PERSONA)
        if args.command == "check":
            persona = load(path)
            shown = [p for p in persona["projects"] if not p["hide"]]
            print(json.dumps({"ok": True, "projects": len(shown), "hidden": len(persona["projects"]) - len(shown),
                              "skills": sum(len(g["items"]) for g in persona["skills"])}))
            return 0
        doc = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(doc, dict):
            raise ValueError(f"{path.name} must hold a JSON object")
        rules = doc.setdefault("rules", {})
        if rules.get("github_user") and str(rules["github_user"]).lower() != args.user.lower():
            raise ValueError(f"rules.github_user is {rules['github_user']!r}, not {args.user!r}")
        rules["github_user"] = args.user
        if args.repos_json:
            listing = json.loads(args.repos_json.read_text(encoding="utf-8"))
            repos = repo_facts(args.user, listing.get("items") if isinstance(listing, dict) else listing)
        else:
            repos = public_repos(args.user, opener)
        counts = merge_github(doc, repos)
        _, errors = validate(doc)
        if errors:
            raise ValueError("after the merge: " + "; ".join(errors))
        if args.write:
            _write_json(path, doc)
        print(json.dumps({**counts, "written": bool(args.write)}))
        return 0
    except FileNotFoundError:
        print(f"persona: no {args.persona or PERSONA}; run `python3 tools/persona.py init` first", file=sys.stderr)
        return 1
    except (ValueError, OSError) as exc:
        print(f"persona: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
