#!/usr/bin/env python3
"""Cold emails, their follow-ups and referral asks, as drafts you send yourself.

job_scraper/outreach.json (gitignored) holds one item per message:

  cold_email  to a founder or hiring lead whose address you found on the
              company's own site or GitHub (`source` is that page). `/coldmail`
              drafts these; the dashboard shows them.
  referral    an ask to someone you know at a company, for one job (#859). When
              the job's deadline is close and nobody has referred you yet, the
              item says so, so you can apply without waiting.

Nothing here sends anything. You copy a draft into your own mail app (the
dashboard's Copy draft button, or the mailto link `list` prints) and press Send
there; then Mark sent records it. A cold email you marked sent gets one follow-up draft once
`outreach.follow_up_after_days` have passed (pipeline_settings.json; one
follow-up for every cold email, at most `max_follow_ups`), and none once you
mark a reply. `daily_cap` stops Mark sent after that many first emails in a day.

Usage:
  python3 tools/outreach.py list
  python3 tools/outreach.py add --json FILE        # one item, as /coldmail writes it
  python3 tools/outreach.py sent ID | replied ID | close ID
  python3 tools/outreach.py due                    # follow-ups and referral nudges due today

Stdlib only.
"""

import argparse
import json
import os
import re
import secrets
import sys
import tempfile
from datetime import date
from pathlib import Path
from urllib.parse import quote, urlsplit

ROOT = Path(__file__).resolve().parent.parent
STORE = ROOT / "job_scraper" / "outreach.json"
KINDS = ("cold_email", "referral")
STATUSES = ("draft", "sent", "replied", "closed")
DEFAULTS = {"follow_up_after_days": 7, "max_follow_ups": 1, "daily_cap": 10, "referral_apply_anyway_days": 3}
EMAIL = re.compile(r"^[A-Za-z0-9._%+\-]{1,64}@(?=.{4,253}$)([A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?\.)+"
                   r"[A-Za-z]{2,24}$")
ID = re.compile(r"^[0-9a-f]{8}$")
LIMITS = {"company": 200, "name": 120, "role": 120, "subject": 200, "body": 4000, "job_key": 200, "notes": 500}


def validate_settings(cfg) -> dict:
    out = dict(DEFAULTS)
    if not isinstance(cfg, dict) or set(cfg) - set(DEFAULTS):
        raise ValueError(f"outreach may set only {sorted(DEFAULTS)}")
    out.update(cfg)
    for key, low, high in (("follow_up_after_days", 1, 60), ("max_follow_ups", 0, 3), ("daily_cap", 1, 100),
                           ("referral_apply_anyway_days", 0, 30)):
        value = out[key]
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise ValueError(f"outreach.{key} must be a whole number from {low} to {high}")
    return out


def _text(item: dict, field: str, required: bool = False) -> str:
    value = item.get(field)
    if value in (None, ""):
        if required:
            raise ValueError(f"{field} is required")
        return ""
    if not isinstance(value, str) or len(value) > LIMITS[field]:
        raise ValueError(f"{field} must be text of at most {LIMITS[field]} characters")
    return value.strip() if field == "body" else " ".join(value.split())


def new_item(given: dict, today: date) -> dict:
    """A checked draft from what /coldmail or the dashboard gives. Raises ValueError."""
    if not isinstance(given, dict):
        raise ValueError("an outreach item must be an object")
    kind = given.get("kind", "cold_email")
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {list(KINDS)}")
    contact = given.get("contact") or {}
    if not isinstance(contact, dict):
        raise ValueError("contact must be an object")
    email = str(contact.get("email") or "").strip()
    if email and not EMAIL.match(email):
        raise ValueError(f"{email[:80]!r} is not an email address")
    source = str(contact.get("source") or "").strip()
    if kind == "cold_email":
        if not email:
            raise ValueError("a cold email needs the address it goes to")
        # Where the address was found, so it can be checked again. An address only the
        # posting gives is still fine to use, but it is never guessed from a name.
        if not source.startswith("https://"):
            raise ValueError("a cold email needs the https:// page where you found the address")
    item = {
        "id": secrets.token_hex(4), "kind": kind, "status": "draft", "created": today.isoformat(),
        "company": _text(given, "company", required=True), "job_key": _text(given, "job_key"),
        "contact": {"name": _text(contact, "name"), "role": _text(contact, "role"), "email": email,
                    "source": source[:500]},
        "subject": _text(given, "subject"), "body": _text(given, "body", required=kind == "cold_email"),
        "notes": _text(given, "notes"), "follow_ups": [],
    }
    deadline = given.get("deadline")
    if deadline:
        try:
            item["deadline"] = date.fromisoformat(str(deadline)).isoformat()
        except ValueError:
            raise ValueError("deadline must be a YYYY-MM-DD date") from None
    item["warnings"] = domain_warnings(item, given.get("company_site"))
    return item


def domain_warnings(item: dict, site) -> list:
    """A heads-up when the address's domain isn't the company's own."""
    email = item["contact"]["email"]
    if not email or not isinstance(site, str) or not site.startswith("https://"):
        return []
    host = (urlsplit(site).hostname or "").lower().removeprefix("www.")
    domain = email.rsplit("@", 1)[1].lower()
    if host and domain != host and not domain.endswith("." + host) and not host.endswith("." + domain):
        return [f"the address is at {domain}, not the company's site {host}: check it's really theirs"]
    return []


# --------------------------------------------------------------------------- store

def load(path: Path = STORE) -> dict:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"version": 1, "items": []}
    except (OSError, ValueError) as exc:
        raise ValueError(f"cannot read {path.name}: {exc}") from exc
    if not isinstance(doc, dict) or not isinstance(doc.get("items"), list):
        raise ValueError(f"{path.name} must hold {{\"items\": [...]}}")
    return doc


def save(path: Path, doc: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".outreach.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _find(doc: dict, item_id: str) -> dict:
    if not isinstance(item_id, str) or not ID.match(item_id):
        raise LookupError("no such message")
    for item in doc["items"]:
        if isinstance(item, dict) and item.get("id") == item_id:
            return item
    raise LookupError("no such message")


def add(path: Path, given: dict, today: date | None = None) -> dict:
    doc = load(path)
    item = new_item(given, today or date.today())
    for other in doc["items"]:
        if (isinstance(other, dict) and other.get("kind") == item["kind"] and other.get("status") != "closed"
                and other.get("company", "").lower() == item["company"].lower()
                and (other.get("contact") or {}).get("email", "").lower() == item["contact"]["email"].lower()
                and other.get("job_key", "") == item["job_key"]):
            raise ValueError("there's already an open message to this person about this")
    doc["items"].append(item)
    save(path, doc)
    return item


def sent_today(doc: dict, today: date) -> int:
    return sum(1 for i in doc["items"] if isinstance(i, dict) and i.get("sent_on") == today.isoformat())


def mark(path: Path, item_id: str, status: str, settings: dict | None = None, today: date | None = None,
         follow_up: int | None = None) -> dict:
    """Record what you did: sent (the first email, or follow-up number `follow_up`), replied or closed."""
    if status not in ("sent", "replied", "closed"):
        raise ValueError("status must be sent, replied or closed")
    cfg = validate_settings(settings or {})
    today = today or date.today()
    doc = load(path)
    item = _find(doc, item_id)
    if status == "sent" and follow_up is not None:
        ups = item.get("follow_ups") or []
        if not isinstance(follow_up, int) or not 0 <= follow_up < len(ups):
            raise LookupError("no such follow-up")
        ups[follow_up]["sent_on"] = today.isoformat()
    elif status == "sent":
        if item.get("status") != "draft":
            raise ValueError(f"this message is already {item.get('status')}")
        if item.get("kind") == "cold_email" and sent_today(doc, today) >= cfg["daily_cap"]:
            raise ValueError(f"you've sent {cfg['daily_cap']} first emails today (outreach.daily_cap); "
                             "send this one tomorrow")
        item["status"], item["sent_on"] = "sent", today.isoformat()
    else:
        item["status"] = status
        item[f"{status}_on"] = today.isoformat()
    save(path, doc)
    return item


def _contact(item: dict) -> dict:
    """The item's contact, or {} when a hand edit left something else there."""
    contact = item.get("contact")
    return contact if isinstance(contact, dict) else {}


def _first_name(item: dict) -> str:
    name = str(_contact(item).get("name") or "")
    return name.split()[0] if name.split() else "there"


def follow_up_text(item: dict) -> dict:
    """A short, plain follow-up in the same thread, for you to edit before you send it."""
    subject = item.get("subject") or ""
    return {"subject": subject if subject.lower().startswith("re:") else f"Re: {subject}".strip(),
            "body": f"Hi {_first_name(item)},\n\nFollowing up on my email from {item.get('sent_on')} in case it "
                    f"got buried. I'm still keen on {item.get('company')} and happy to share more about my work "
                    "if that helps.\n\nThanks for your time."}


def due(path: Path, settings: dict | None = None, today: date | None = None, write: bool = False,
        deadlines: dict | None = None) -> dict:
    """Follow-ups that are due (drafted into the item when `write`), and referral asks to stop waiting on.

    `deadlines` maps a job_key to its deadline, for referral asks whose item has none.
    """
    cfg = validate_settings(settings or {})
    today = today or date.today()
    doc = load(path)
    follow_ups, apply_anyway = [], []
    for item in doc["items"]:
        if not isinstance(item, dict):
            continue
        if item.get("kind") == "cold_email" and item.get("status") == "sent" and item.get("sent_on"):
            ups = item.setdefault("follow_ups", [])
            if not isinstance(ups, list) or not all(isinstance(u, dict) for u in ups):
                continue  # a hand edit broke this one; the rest still count
            last = max([str(u.get("sent_on") or "") for u in ups] + [str(item["sent_on"])])
            unsent = [u for u in ups if not u.get("sent_on")]
            try:
                waited = (today - date.fromisoformat(last)).days
            except ValueError:
                continue
            if unsent:
                follow_ups.append({"id": item["id"], "company": item.get("company"), "index": ups.index(unsent[0])})
            elif len(ups) < cfg["max_follow_ups"] and waited >= cfg["follow_up_after_days"]:
                draft = {**follow_up_text(item), "drafted": today.isoformat()}
                if write:
                    ups.append(draft)
                follow_ups.append({"id": item["id"], "company": item.get("company"), "index": len(ups) - 1
                                   if write else len(ups), "new": True})
        elif item.get("kind") == "referral" and item.get("status") in ("draft", "sent"):
            deadline = item.get("deadline") or (deadlines or {}).get(item.get("job_key"))
            try:
                left = (date.fromisoformat(str(deadline)) - today).days if deadline else None
            except ValueError:
                left = None
            if left is not None and left <= cfg["referral_apply_anyway_days"]:
                apply_anyway.append({"id": item["id"], "company": item.get("company"), "job_key": item.get("job_key"),
                                     "days_left": left})
    if write:
        save(path, doc)
    return {"follow_ups": follow_ups, "apply_anyway": apply_anyway, "sent_today": sent_today(doc, today),
            "daily_cap": cfg["daily_cap"]}


def mailto(item: dict, follow_up: int | None = None) -> str | None:
    """A mailto: link that opens your mail app with the draft filled in, or None with no address."""
    email = str(_contact(item).get("email") or "")
    if not EMAIL.match(email):
        return None
    text = item if follow_up is None else (item.get("follow_ups") or [{}])[follow_up]
    if not isinstance(text, dict):
        return None
    query = f"subject={quote(text.get('subject') or '', safe='')}&body={quote(text.get('body') or '', safe='')}"
    return f"mailto:{quote(email, safe='@')}?{query}"


def view(path: Path = STORE, settings: dict | None = None, today: date | None = None,
         links: bool = False) -> dict:
    """What the dashboard shows: every readable item and what is due. With `links` (the CLI's list),
    each draft also gets a mailto link; the dashboard page never carries one."""
    doc = load(path)
    items = []
    for item in doc["items"]:
        if not isinstance(item, dict):
            continue
        shown = {**item, "contact": _contact(item),
                 "follow_ups": [u for u in item.get("follow_ups") or [] if isinstance(u, dict)]
                 if isinstance(item.get("follow_ups"), list) else []}
        if links:
            shown["mailto"] = mailto(item) if item.get("status") == "draft" else None
            shown["follow_up_links"] = [mailto(item, i) for i in range(len(shown["follow_ups"]))]
        items.append(shown)
    return {"items": items, "due": due(path, settings, today)}


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if getattr(stream, "reconfigure", None):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="every message and what is due")
    add_cmd = sub.add_parser("add", help="add one draft from a JSON file")
    add_cmd.add_argument("--json", type=Path, required=True, metavar="FILE", help="a JSON file holding the draft")
    for name in ("sent", "replied", "close"):
        cmd = sub.add_parser(name, help=f"mark a message {name if name != 'close' else 'closed'}")
        cmd.add_argument("id")
    sub.add_parser("due", help="draft the follow-ups due today and list referral asks to stop waiting on")
    args = parser.parse_args(argv)
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import pipeline
        try:
            settings = pipeline.load_settings(pipeline.SETTINGS).get("outreach")
        except ValueError:
            settings = None
        if args.command == "list":
            result = view(STORE, settings, links=True)
        elif args.command == "add":
            result = add(STORE, json.loads(args.json.read_text(encoding="utf-8")))
        elif args.command == "due":
            result = due(STORE, settings, write=True)
        else:
            result = mark(STORE, args.id, {"sent": "sent", "replied": "replied", "close": "closed"}[args.command],
                          settings)
    except (LookupError, ValueError, OSError) as exc:
        print(f"outreach: {str(exc).strip(chr(39))}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
