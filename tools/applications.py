#!/usr/bin/env python3
"""One-tap apply: record an application in the tracker, never submit it.

The dashboard's Apply button calls `prepare` once you have looked over a
lead and its tailored CV (tools/persona_cv.py). It:

  1. refuses a lead your filters failed (a pay floor, a country), and asks
     for a second tap on one your filters held for review;
  2. needs the CV built for that lead;
  3. writes the lead to job_search_tracker.csv as `drafted`, the same row
     `/apply` Step 6b writes, with the CV, the fit score and the posting link;
  4. hands back the posting's link, so you submit on the employer's own page.

Nothing is sent or submitted here, as with `/apply`. When you have submitted,
the Applied button (`mark_applied`) moves the row to `applied` with today's
date, as `/outcome` does. `/outcome`, `/gmail-sync` and `/rank` read the row
like any other.

The tracker keeps the framework's rule that no field is ever quoted: commas
and line breaks are taken out of what this writes (see
tests/test_tracker_notes_csv_safe.py).

Usage:
  python3 tools/applications.py prepare --job KEY [--confirm-review]
  python3 tools/applications.py applied --job KEY

Stdlib only.
"""

import argparse
import csv
import io
import json
import os
import sys
import tempfile
from datetime import date
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import persona_cv  # noqa: E402
from rank_state import STATE, TRACKER, load_state, norm  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
HEADER = ["date", "company", "sector", "role", "role_type", "channel", "status", "contact_person",
          "fit_rating", "notes", "cv_file", "cover_letter_file", "source", "deadline"]
FINAL = {"hired", "rejected", "no_response", "no response", "offer_declined", "offer declined", "withdrawn"}
PORTALS = {"himalayas-search", "linkedin-search"}


def _cell(value) -> str:
    """A tracker cell: one line, no comma and no double quote, so the row is never quoted."""
    return " ".join(str(value if value is not None else "").replace(",", " ").replace('"', "'").split())


def _link(value) -> str:
    """A link or path for a tracker cell: what would make csv quote it is percent-encoded, so it still works."""
    text = "".join(str(value if value is not None else "").split())
    return text.replace("%", "%25").replace(",", "%2C").replace('"', "%22") if '"' in text or "," in text else text


def read_tracker(path: Path) -> tuple[list, list]:
    """(header, rows as lists). A missing tracker is the standard header and no rows."""
    if not path.is_file():
        return list(HEADER), []
    with path.open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.reader(fh))
    if not rows or "company" not in [h.strip() for h in rows[0]]:
        raise ValueError(f"{path.name} has no header row; fix it by hand before using the Apply button")
    header = [h.strip() for h in rows[0]]
    if header[-1] != "deadline" and "deadline" not in header:
        header.append("deadline")  # as /apply Step 6b.1: the header only, no data row changes
    return header, rows[1:]


def write_tracker(path: Path, header: list, rows: list) -> None:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tracker.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(buf.getvalue())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _find(header: list, rows: list, company: str, role: str) -> int | None:
    """The index of the open row for this company and role, or None."""
    ci, ri, si = header.index("company"), header.index("role"), header.index("status")
    for index, row in enumerate(rows):
        cells = row + [""] * (len(header) - len(row))
        if (norm(cells[ci]), norm(cells[ri])) == (norm(company), norm(role)) \
                and cells[si].strip().lower() not in FINAL:
            return index
    return None


def cv_file(entry: dict, base: Path = persona_cv.OUT) -> Path | None:
    """The built CV for this lead (the PDF when there is one), or None."""
    folder = persona_cv.out_dir_for(entry, base)
    for name in ("cv.pdf", "cv.html"):
        if (folder / name).is_file():
            return folder / name
    return None


def _channel(entry: dict) -> str:
    portal = str(entry.get("portal") or "")
    return "portal" if portal in PORTALS else "online"


def layout_problems(folder: Path) -> list:
    """What the CV in `folder` got wrong in its measured layout (persona_cv.build), or [] when it
    was fine or wasn't measured (no Typst)."""
    try:
        record = json.loads((folder / "cv.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    layout = record.get("layout") if isinstance(record, dict) else None
    if not isinstance(layout, dict) or layout.get("ok") is not False:
        return []
    found = [f"{p.get('where')}: {p.get('why')}" for p in layout.get("problems") or [] if isinstance(p, dict)]
    return found or ["its layout check failed"]


def prepare(key: str, *, state: Path = STATE, tracker: Path = TRACKER, cv_base: Path = persona_cv.OUT,
            root: Path = ROOT, confirm_review: bool = False, today: date | None = None) -> dict:
    """Record one lead as `drafted` and return where to submit it. Raises ValueError to refuse."""
    _, seen = load_state(state)
    entry = seen.get(key)
    if not isinstance(entry, dict):
        raise LookupError("no such lead")
    verdict = entry.get("filter_verdict")
    reasons = [r for r in entry.get("filter_reasons") or [] if isinstance(r, str)]
    if verdict == "fail":
        raise ValueError("your filters turned this lead down (" + "; ".join(reasons[:3] or ["see Filters"]) +
                         "). Change a filter if you want to apply anyway.")
    if verdict == "review" and not confirm_review:
        return {"needs_confirmation": True,
                "why": "your filters couldn't check everything on this lead: " + "; ".join(reasons[:3])}
    url = entry.get("url")
    if not isinstance(url, str) or not url.startswith(("https://", "http://")):
        raise ValueError("this lead has no link to apply on")
    cv = cv_file(entry, cv_base)
    if cv is None:
        raise ValueError("build the CV for this lead first, and look it over")
    broken = layout_problems(cv.parent)
    if broken:
        raise ValueError("this CV breaks the layout rules (" + "; ".join(broken[:3]) + "); rebuild it first")
    today = today or date.today()
    header, rows = read_tracker(tracker)
    company, role = _cell(entry.get("company")), _cell(entry.get("title"))
    facts = entry.get("filter_facts") if isinstance(entry.get("filter_facts"), dict) else {}
    fit = entry.get("rank_score") if isinstance(entry.get("rank_score"), (int, float)) else entry.get("fit_score")
    values = {"cv_file": _link(cv.resolve().relative_to(root.resolve()).as_posix() if cv.resolve().is_relative_to(
        root.resolve()) else str(cv)),
        "fit_rating": "" if isinstance(fit, bool) or not isinstance(fit, (int, float)) else str(round(fit)),
        "source": _link(url), "deadline": _cell(entry.get("deadline"))}
    index = _find(header, rows, company, role)
    if index is None:
        row = {f: "" for f in header}
        row.update(values)
        row.update({"date": today.isoformat(), "company": company, "role": role, "status": "drafted",
                    "role_type": _cell(facts.get("role_type")), "channel": _channel(entry),
                    "notes": f"recorded from the dashboard {today.isoformat()}"})
        rows.append([row[f] for f in header])
        action = "added"
    else:
        # As /apply Step 6b.4: never move a row backwards; refresh the files and links.
        cells = rows[index] + [""] * (len(header) - len(rows[index]))
        for field, value in values.items():
            if value or field != "deadline":
                cells[header.index(field)] = value
        if cells[header.index("status")].strip().lower() == "drafted":
            cells[header.index("date")] = today.isoformat()
        rows[index] = cells
        action = "updated"
    write_tracker(tracker, header, rows)
    return {"recorded": action, "status": "drafted", "apply_url": url, "cv_file": values["cv_file"]}


def mark_applied(key: str, *, state: Path = STATE, tracker: Path = TRACKER, today: date | None = None) -> dict:
    """Move this lead's `drafted` row to `applied`, dated today. A row past drafted is left alone."""
    _, seen = load_state(state)
    entry = seen.get(key)
    if not isinstance(entry, dict):
        raise LookupError("no such lead")
    header, rows = read_tracker(tracker)
    index = _find(header, rows, _cell(entry.get("company")), _cell(entry.get("title")))
    if index is None:
        raise ValueError("this lead isn't in your tracker yet; press Apply first")
    cells = rows[index] + [""] * (len(header) - len(rows[index]))
    status = cells[header.index("status")].strip().lower()
    if status != "drafted":
        return {"status": status, "changed": False}
    cells[header.index("status")] = "applied"
    cells[header.index("date")] = (today or date.today()).isoformat()
    rows[index] = cells
    write_tracker(tracker, header, rows)
    return {"status": "applied", "changed": True}


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if getattr(stream, "reconfigure", None):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    prep = sub.add_parser("prepare", help="record a lead as drafted and print where to apply")
    prep.add_argument("--job", required=True)
    prep.add_argument("--confirm-review", action="store_true",
                      help="record it although your filters held it for review")
    done = sub.add_parser("applied", help="mark a drafted lead as applied, dated today")
    done.add_argument("--job", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "prepare":
            result = prepare(args.job, confirm_review=args.confirm_review)
        else:
            result = mark_applied(args.job)
    except (LookupError, ValueError, OSError) as exc:
        print(f"applications: {str(exc).strip(chr(39))}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
