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

### From the dashboard

Open a lead and use **Reach out**:

- **Draft cold email** runs Claude Code with web search and fetch only (the
  `web_search` step in `pipeline_settings.json`, so it shows only when Claude
  web search is on). It looks for a founder, CTO or hiring contact on the
  company's own site, its GitHub or the posting, and drafts a short email that
  names the projects the lead's CV shows.
- **Ask for a referral** asks for the name of someone you know there.
  - Type a name (with how you know them and, if you have it, their address) and
    Claude Code drafts the ask with no tools (the `tailoring` step). Someone who
    knows you is the strongest referral, so this always wins over a pick.
  - Leave it blank and Claude Code (the `web_search` step) finds the best person
    to ask: someone named on the company's own team, about, careers or blog
    pages or its GitHub organisation, on the team the role is in (an engineer
    on that product beats a founder, who beats a recruiter). The draft shows
    who they are, the page that names them and why they're the one. Their
    address is kept only if that page shows it; otherwise the draft has none,
    and you reach them where the page shows. LinkedIn is never searched, so
    people you'd only find there (your college's alumni, say) are yours to name.

`tools/outreach_draft.py` checks each draft before it's kept, and refuses one
that breaks a rule, saying which:

| Check | Why |
|---|---|
| The address is on the `https://` page given as its source, fetched again here, and a person Claude found is named there | An address or a person Claude made up, or read off a search snippet, never reaches your draft |
| That page is on the company's site, the posting's site or GitHub, and isn't a private or numeric address | No email-finder sites, no requests to your own network |
| It names at least one of your projects, and every number and link in it is yours or the posting's | Nothing is claimed about you that you didn't write |
| No em dashes, a subject of at most 8 words, 100 to 200 words (50 to 160 for a referral ask) | Short, in your voice |

A lead your filters failed gets no draft, and a lead with an open cold email
(or an open ask to the same person) gets no second one. From a terminal:

```bash
python3 tools/outreach_draft.py cold --job KEY
python3 tools/outreach_draft.py referral --job KEY --name "Ravi" --how "college senior" [--email ADDR]
python3 tools/outreach_draft.py referral --job KEY                # Claude finds the person to ask
```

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
