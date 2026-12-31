#!/usr/bin/env python3
"""Reply odds: what your own applications say about a fit score.

The fit score is a skills match, not a prediction (FIT_SCORE.md). Once you
have logged how your applications went (`/outcome`, `/gmail-sync`, the
dashboard's Applied button), this turns it into one: for each fit band (your
pipeline_settings.json `fit_bands`), the share of submitted applications that
got a reply worth having, an interview or further.

  reply     interview, offer, hired, offer_declined
  no reply  rejected, no_response, and applied rows quiet for `quiet_days` (30)
  left out  drafted (never sent), withdrawn, and applied rows still inside the
            30 days, which may yet hear back

Each band's estimate is pulled toward your overall rate until the band has
data of its own (a Beta prior worth two applications), so a band with one
application never shows 0% or 100%. Below `min_applications` (5) in all, it
says there isn't enough yet instead of a number.

Usage:
  python3 tools/reply_odds.py

Stdlib only.
"""

import json
import os
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rank_state import TRACKER, read_tracker_rows  # noqa: E402

REPLY = {"interview", "offer", "hired", "offer_declined", "offer declined"}
NO_REPLY = {"rejected", "no_response", "no response"}
PRIOR_WEIGHT = 2.0
QUIET_DAYS = 30
MIN_APPLICATIONS = 5


def band(score: float, bands: dict) -> str:
    return "high" if score >= bands["high"] else "medium" if score >= bands["medium"] else "low"


def outcomes(rows: list, today: date, quiet_days: int = QUIET_DAYS) -> list[tuple[float, bool]]:
    """(fit score, replied) for every submitted application whose outcome is known."""
    out = []
    for row in rows:
        try:
            fit = float(str(row.get("fit_rating") or "").strip())
        except ValueError:
            continue
        status = "_".join(str(row.get("status") or "").strip().lower().split())
        if status in REPLY or status.replace("_", " ") in REPLY:
            out.append((fit, True))
        elif status in NO_REPLY or status.replace("_", " ") in NO_REPLY:
            out.append((fit, False))
        elif status == "applied":
            try:
                sent = date.fromisoformat(str(row.get("date") or "").strip())
            except ValueError:
                continue
            if (today - sent).days >= quiet_days:
                out.append((fit, False))
    return out


def model(rows: list, bands: dict, today: date | None = None, min_applications: int = MIN_APPLICATIONS) -> dict:
    """{"ready", "n", "overall", "bands": {band: {"n", "replies", "odds"}}}; odds in percent."""
    data = outcomes(rows, today or date.today())
    n = len(data)
    replies = sum(1 for _, replied in data if replied)
    overall = (replies + 1) / (n + 2)  # Laplace: never exactly 0 or 1
    result = {"ready": n >= min_applications, "n": n, "replies": replies, "overall": round(100 * overall),
              "bands": {}}
    for name in ("high", "medium", "low"):
        mine = [replied for fit, replied in data if band(fit, bands) == name]
        odds = (sum(mine) + PRIOR_WEIGHT * overall) / (len(mine) + PRIOR_WEIGHT)
        result["bands"][name] = {"n": len(mine), "replies": sum(mine), "odds": round(100 * odds)}
    return result


def odds_for(score, learned: dict, bands: dict) -> dict | None:
    """The reply odds for one fit score, or None when there isn't enough to say."""
    if not learned.get("ready") or isinstance(score, bool) or not isinstance(score, (int, float)):
        return None
    name = band(score, bands)
    return {"band": name, **learned["bands"][name]}


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if getattr(stream, "reconfigure", None):
            stream.reconfigure(encoding="utf-8")
    import pipeline
    try:
        bands = pipeline.load_settings(pipeline.SETTINGS)["fit_bands"]
    except ValueError:
        bands = pipeline.DEFAULT_SETTINGS["fit_bands"]
    try:
        learned = model(read_tracker_rows(Path(TRACKER)), bands)
    except (OSError, UnicodeDecodeError) as exc:
        print(f"reply_odds: cannot read the tracker: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(learned, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
