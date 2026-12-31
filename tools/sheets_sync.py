#!/usr/bin/env python3
"""A one-way copy of your leads, applications and outreach for Google Sheets.

Notion stays the main store (NOTION_STORE.md); this is the optional sheet next
to it, for when you'd rather sort and share a spreadsheet. Nothing comes back
from the sheet.

  python3 tools/sheets_sync.py export [--out DIR]
      writes leads.csv, applications.csv and outreach.csv (default:
      reports/sheets/, gitignored). File > Import in Google Sheets takes them.

  python3 tools/sheets_sync.py push --sheet SPREADSHEET_ID
      writes the same three tables to tabs named Leads, Applications and
      Outreach in a spreadsheet you own, through the Sheets API. It needs an
      OAuth access token with the spreadsheets scope in GOOGLE_SHEETS_TOKEN,
      for example `gcloud auth print-access-token --scopes=https://www.googleapis.com/auth/spreadsheets`
      (it lasts about an hour). The token is read from the environment only and
      never written anywhere. Make the three tabs once; each push replaces
      what they hold.

What is copied: a lead's title, company, link, location, pay, filter verdict,
fit score, company quality, your decision and dates; the tracker's columns;
each outreach message's company, contact, status and dates. Posting text,
your persona and email bodies are never copied. A cell that would start a
spreadsheet formula (=, +, -, @) is written as text.

Stdlib only.
"""

import argparse
import csv
import http.client
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import job_filters  # noqa: E402
import outreach  # noqa: E402
from rank_state import STATE, TRACKER, load_state, read_tracker_rows  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "reports" / "sheets"
API = "https://sheets.googleapis.com/v4/spreadsheets"
SHEET_ID = re.compile(r"^[A-Za-z0-9_-]{20,100}$")
MAX_CELL = 2000
LEAD_COLUMNS = ["key", "title", "company", "url", "location", "pay", "pay_in_my_terms", "filter_verdict",
                "remote_label", "fit_score", "rank_score", "company_quality", "user_decision", "status",
                "first_seen", "posted_date", "deadline"]
APPLICATION_COLUMNS = ["date", "company", "role", "role_type", "channel", "status", "fit_rating", "source",
                       "deadline", "cv_file"]
OUTREACH_COLUMNS = ["id", "kind", "company", "contact_name", "contact_role", "contact_email", "status", "created",
                    "sent_on", "replied_on", "follow_ups_sent", "job_key"]


def safe(value) -> str:
    """A cell as text: one line, capped, never a formula."""
    text = " ".join(str(value if value is not None else "").split())[:MAX_CELL]
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text


def _unguard(cell: str) -> str:
    return cell[1:] if cell[:1] == "'" and cell[1:2] in ("=", "+", "-", "@") else cell


def _pay(pay) -> str:
    if not isinstance(pay, dict):
        return ""
    low, high = pay.get("min"), pay.get("max")
    amount = f"{low:,.0f}" if isinstance(low, (int, float)) else ""
    if isinstance(high, (int, float)) and high != low:
        amount = f"{amount}-{high:,.0f}" if amount else f"{high:,.0f}"
    return f"{pay.get('currency') or ''} {amount} / {pay.get('period') or '?'}".strip() if amount else ""


def tables(state: Path = STATE, tracker: Path = TRACKER, store: Path = outreach.STORE,
           filters_path: Path | None = None) -> dict:
    """{"Leads": rows, "Applications": rows, "Outreach": rows}, each a list of lists with a header row."""
    try:
        filters = job_filters.load_config(filters_path or job_filters.CONFIG)
    except (OSError, ValueError):
        filters = None
    leads = [LEAD_COLUMNS]
    if state.is_file():
        _, seen = load_state(state)
        for key, entry in seen.items():
            if not isinstance(entry, dict):
                continue
            facts = entry.get("filter_facts") if isinstance(entry.get("filter_facts"), dict) else {}
            mine = job_filters.pay_in_my_terms(facts.get("pay"), filters) if filters else None
            quality = None
            if filters:
                quality = job_filters.company_quality({**facts, "company": facts.get("company") or entry.get(
                    "company")}, filters)[0]
            row = {**{c: entry.get(c) for c in LEAD_COLUMNS}, "key": key, "pay": _pay(facts.get("pay")),
                   "pay_in_my_terms": _pay(mine), "company_quality": quality}
            leads.append([safe(row[c]) for c in LEAD_COLUMNS])
    applications = [APPLICATION_COLUMNS]
    for row in read_tracker_rows(tracker):
        applications.append([safe(row.get(c)) for c in APPLICATION_COLUMNS])
    messages = [OUTREACH_COLUMNS]
    for item in outreach.load(store)["items"]:
        if not isinstance(item, dict):
            continue
        contact = item.get("contact") or {}
        sent = sum(1 for u in item.get("follow_ups") or [] if isinstance(u, dict) and u.get("sent_on"))
        values = {**item, "contact_name": contact.get("name"), "contact_role": contact.get("role"),
                  "contact_email": contact.get("email"), "follow_ups_sent": sent}
        messages.append([safe(values.get(c)) for c in OUTREACH_COLUMNS])
    return {"Leads": leads, "Applications": applications, "Outreach": messages}


def export(out: Path, data: dict) -> list:
    out.mkdir(parents=True, exist_ok=True)
    written = []
    for name, rows in data.items():
        path = out / f"{name.lower()}.csv"
        with path.open("w", encoding="utf-8", newline="") as fh:
            csv.writer(fh, lineterminator="\n").writerows(rows)
        written.append(str(path))
    return written


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def push(sheet_id: str, data: dict, token: str, opener=None, timeout: float = 30) -> dict:
    """Replace the three tabs' contents. Raises ValueError with what went wrong."""
    if not SHEET_ID.match(sheet_id or ""):
        raise ValueError("that isn't a spreadsheet id (the long part of its link, between /d/ and /edit)")
    if not token:
        raise ValueError("set GOOGLE_SHEETS_TOKEN to an OAuth access token with the spreadsheets scope")
    opener = opener or urllib.request.build_opener(_NoRedirect).open
    counts = {}
    for tab, rows in data.items():
        # RAW input stores each value as typed, never as a formula, so the CSV's guard quote would show.
        rows = [[_unguard(cell) for cell in row] for row in rows]
        for path, method, body in ((f"/{sheet_id}/values/{quote(tab)}:clear", "POST", {}),
                                   (f"/{sheet_id}/values/{quote(tab)}!A1?valueInputOption=RAW", "PUT",
                                    {"range": f"{tab}!A1", "majorDimension": "ROWS", "values": rows})):
            request = urllib.request.Request(API + path, data=json.dumps(body).encode("utf-8"), method=method,
                                             headers={"Authorization": f"Bearer {token}",
                                                      "Content-Type": "application/json"})
            try:
                with opener(request, timeout=timeout) as response:
                    response.read(1024 * 1024)
            except urllib.error.HTTPError as exc:
                hint = {400: f"is there a tab named {tab}?", 401: "the token has expired; get a new one",
                        403: "the token can't edit this spreadsheet", 404: "no such spreadsheet"}.get(exc.code, "")
                raise ValueError(f"Google Sheets answered {exc.code} for {tab}: {hint}".rstrip(": ")) from None
            except (OSError, http.client.HTTPException) as exc:
                raise ValueError(f"could not reach Google Sheets ({type(exc).__name__})") from None
        counts[tab] = len(rows) - 1
    return counts


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if getattr(stream, "reconfigure", None):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    exp = sub.add_parser("export", help="write leads, applications and outreach as CSV files")
    exp.add_argument("--out", type=Path, default=OUT)
    psh = sub.add_parser("push", help="replace the Leads, Applications and Outreach tabs of a spreadsheet")
    psh.add_argument("--sheet", required=True)
    args = parser.parse_args(argv)
    try:
        data = tables()
        if args.command == "export":
            print(json.dumps({"written": export(args.out, data)}))
        else:
            print(json.dumps({"rows": push(args.sheet, data, os.environ.get("GOOGLE_SHEETS_TOKEN", ""))}))
        return 0
    except (ValueError, OSError) as exc:
        print(f"sheets_sync: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
