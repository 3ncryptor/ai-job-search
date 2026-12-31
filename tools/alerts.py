#!/usr/bin/env python3
"""Alerts for strong opportunities: a job that passes your rules and fits you well.

After each scheduled run (tools/pipeline.py), every job that

  - passes your filters (pay floor, places, role type: `filter_verdict` pass),
  - has a fit score, or a Claude rank when it was ranked, of at least
    `alerts.min_score` (pipeline_settings.json),
  - and you haven't skipped,

is alerted once. It is listed in job_scraper/alerts.json (gitignored), which
the dashboard shows at the top of Leads, and, when you set `alerts.ntfy_url`,
sent to your phone through ntfy (https://ntfy.sh, free; install its app and
subscribe to a topic name only you know). One message per run, with up to five
jobs: title, company, score and the posting's link. Nothing else about you or
the job leaves the computer.

`alerts.enabled` is off until you turn it on.

Stdlib only.
"""

import http.client
import json
import os
import re
import tempfile
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
STORE = ROOT / "job_scraper" / "alerts.json"
DEFAULTS = {"enabled": False, "min_score": 75, "ntfy_url": ""}
MAX_PER_MESSAGE = 5
MAX_KEPT = 2000  # keys kept so a job is never alerted twice; old ones roll off
RETRY_DAYS = 7  # how long an alert ntfy couldn't take is tried again
TOPIC_URL = re.compile(r"^https://[a-z0-9.-]+(?::\d{1,5})?/[A-Za-z0-9_-]{6,64}$")


def validate_settings(cfg) -> dict:
    out = dict(DEFAULTS)
    if not isinstance(cfg, dict) or set(cfg) - set(DEFAULTS):
        raise ValueError(f"alerts may set only {sorted(DEFAULTS)}")
    out.update(cfg)
    if not isinstance(out["enabled"], bool):
        raise ValueError("alerts.enabled must be true or false")
    score = out["min_score"]
    if isinstance(score, bool) or not isinstance(score, int) or not 0 <= score <= 100:
        raise ValueError("alerts.min_score must be a whole number from 0 to 100")
    url = out["ntfy_url"]
    if not isinstance(url, str) or (url and not TOPIC_URL.match(url)):
        raise ValueError("alerts.ntfy_url must be empty or an https:// topic link, such as "
                         "https://ntfy.sh/<a long topic name only you know>")
    return out


def _score(entry: dict):
    rank = entry.get("rank_score")
    if isinstance(rank, (int, float)) and not isinstance(rank, bool):
        return rank
    fit = entry.get("fit_score")
    return fit if isinstance(fit, (int, float)) and not isinstance(fit, bool) else None


def load(path: Path = STORE) -> dict:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"alerted": []}
    except (OSError, ValueError):
        return {"alerted": []}  # a broken record costs a repeat alert, never a missed one
    return doc if isinstance(doc, dict) and isinstance(doc.get("alerted"), list) else {"alerted": []}


def pick(seen: dict, settings: dict, already: set) -> list[dict]:
    """The jobs to alert now, best first."""
    cfg = validate_settings(settings)
    found = []
    for key, entry in seen.items():
        if not isinstance(entry, dict) or key in already:
            continue
        score = _score(entry)
        if (entry.get("filter_verdict") == "pass" and score is not None and score >= cfg["min_score"]
                and entry.get("user_decision") != "skip" and entry.get("status") in ("new", "ranked", None)):
            found.append({"key": key, "title": str(entry.get("title") or "")[:200],
                          "company": str(entry.get("company") or "")[:200], "score": round(score),
                          "url": entry.get("url") if str(entry.get("url") or "").startswith("https://") else ""})
    found.sort(key=lambda a: -a["score"])
    return found


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def send(url: str, items: list, opener=None, timeout: float = 15) -> None:
    """One ntfy message for up to MAX_PER_MESSAGE jobs. Raises ValueError when it can't be sent."""
    shown = items[:MAX_PER_MESSAGE]
    lines = [f"{a['title']} at {a['company']} ({a['score']})" for a in shown]
    if len(items) > len(shown):
        lines.append(f"and {len(items) - len(shown)} more on your dashboard")
    headers = {"Title": f"{len(items)} strong job match{'es' if len(items) != 1 else ''}", "Tags": "briefcase",
               "Content-Type": "text/plain; charset=utf-8"}
    if shown[0]["url"]:
        headers["Click"] = shown[0]["url"]
    request = urllib.request.Request(url, data="\n".join(lines).encode("utf-8"), method="POST", headers=headers)
    opener = opener or urllib.request.build_opener(_NoRedirect).open
    try:
        with opener(request, timeout=timeout) as response:
            response.read(64 * 1024)
    except urllib.error.HTTPError as exc:
        raise ValueError(f"ntfy answered {exc.code}") from None
    except (OSError, http.client.HTTPException) as exc:
        raise ValueError(f"could not reach {urlsplit(url).hostname} ({type(exc).__name__})") from None


def run(seen: dict, settings: dict, path: Path = STORE, today: date | None = None, opener=None) -> dict:
    """Alert the new strong matches and record them. Returns {"alerted": n, "sent": bool, "resent"?, "error"?}."""
    cfg = validate_settings(settings)
    if not cfg["enabled"]:
        return {"alerted": 0, "sent": False}
    doc = load(path)
    today = today or date.today()
    already = {a.get("key") for a in doc["alerted"] if isinstance(a, dict)}
    items = pick(seen, cfg, already)
    # Alerts ntfy couldn't take on an earlier run, from the last week, go out with this run's.
    since = date.fromordinal(today.toordinal() - RETRY_DAYS).isoformat()
    waiting = [a for a in doc["alerted"] if isinstance(a, dict) and a.get("pushed") is False
               and str(a.get("date") or "") >= since] if cfg["ntfy_url"] else []
    if not items and not waiting:
        return {"alerted": 0, "sent": False}
    result = {"alerted": len(items), "sent": False}
    pushed = None  # not tried: no ntfy topic set
    if cfg["ntfy_url"]:
        try:
            send(cfg["ntfy_url"], items + waiting, opener)
            result["sent"], pushed = True, True
            if waiting:
                result["resent"] = len(waiting)
        except ValueError as exc:
            result["error"] = str(exc)  # still recorded below, so the dashboard shows them, and tried again
            pushed = False
    if pushed:
        for a in waiting:
            a["pushed"] = True
    new = [{**a, "date": today.isoformat(), **({} if pushed is None else {"pushed": pushed})} for a in items]
    doc["alerted"] = (doc["alerted"] + new)[-MAX_KEPT:]
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".alerts.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return result
