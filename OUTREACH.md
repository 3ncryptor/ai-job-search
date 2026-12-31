# Cold emails, follow-ups and referral asks

Some of the best internships are never posted. This keeps track of the emails
you send to founders and hiring leads, the one follow-up each gets, and the
referral asks you make for a posted job. **Nothing here sends an email.** You
copy each draft into your own mail app and press Send there.

## Draft one

```bash
/coldmail globex                 # a speculative email to a company
/coldmail <lead key or URL>      # an email about one posting
```

`/coldmail` finds the right person on the company's own pages (its team page,
its GitHub), never by guessing an address from a name. It writes a short draft
in your voice that names only your own public projects (`persona.json`), and
stores it in `job_scraper/outreach.json` (gitignored) through
`tools/outreach.py`. A lead your filters failed is not emailed.

A cold email needs the address and the `https://` page it was found on, so it
can be checked again. A referral ask needs neither: it is for someone you
already know, about one job.

## Send it yourself

The dashboard's **Outreach** view (key `8`) lists every message by where it
stands: follow-up due, drafts to send, sent and waiting, replied, closed.

1. **Copy draft** puts the address, subject and text on your clipboard. Paste
   it into your mail app and send it there.
2. **Mark sent** records the date.
3. **They replied** or **Close** when it's over.

The same from a terminal:

```bash
python3 tools/outreach.py list                  # every message, with a mailto link for each draft
python3 tools/outreach.py sent ID | replied ID | close ID
python3 tools/outreach.py due                   # draft the follow-ups due today
```

## Follow-ups and nudges

A cold email you marked sent gets one follow-up draft after
`follow_up_after_days`, and none once you mark a reply. **Draft due
follow-ups** in the Outreach view (or `outreach.py due`) writes them; you send each the same way and mark it sent.

A referral ask whose job deadline is `referral_apply_anyway_days` away, with
no referral yet, shows a note to apply without waiting.

`/gmail-sync` reads replies to your cold emails and marks them replied. A cold
email is not a tracker row: `/outcome` and the tracker stay about applications.

## Settings

In `pipeline_settings.json` under `outreach`, or on the dashboard's Search page:

| Setting | Meaning | Default |
|---|---|---|
| `follow_up_after_days` | Days after a sent cold email before its follow-up is drafted | `7` |
| `max_follow_ups` | Follow-ups per cold email | `1` |
| `daily_cap` | First emails you can mark sent in one day | `10` |
| `referral_apply_anyway_days` | Days before a job's deadline when a referral ask says to apply anyway | `3` |

Your college or employer may ask you to clear contact with a company first.
Check before you send.
