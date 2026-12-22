# The dashboard

A small local page for looking through your job search and making quick calls, without typing a slash command for each one.

```bash
python3 tools/dashboard.py --open        # Windows: python tools\dashboard.py --open
```

It opens http://127.0.0.1:8765. Use `--port 8766` if that port is busy. Stop it with Ctrl+C. Python's standard library is all it needs.

## Jobs from Notion

```bash
python3 tools/dashboard.py --source notion --open
```

With `--source notion` the Leads view reads your Notion database (set it up as [NOTION_STORE.md](NOTION_STORE.md) says) through the server, so the token never reaches the page. Each lead shows its Notion row, or the copy on this computer where the job changed here since the last sync; a decision you made in Notion shows at once. Leads Notion doesn't have yet, such as ones your filters failed, still show from `seen_jobs.json`, and a row only Notion has shows too, to decide in Notion. Shortlist and Skip write `seen_jobs.json` and the row's Decision together. If Notion is out of reach, the sidebar says so and the page shows the copy on this computer; a decision made then reaches Notion on the next sync. Notion is read at most every 30 seconds; **Reload your files** in the command menu reads it now (at most every 5 seconds, so Notion's request limit stays free for your syncs).

## What it shows

| View | Reads | What you can do |
|---|---|---|
| **Leads** | `job_scraper/seen_jobs.json` (written by `/scrape`, `/rank` and `tools/pipeline.py`), or your Notion database with `--source notion` | Browse every lead with its filter verdict, remote label, pay, skills match ([FIT_SCORE.md](FIT_SCORE.md)) and rank score. Leads are grouped by where they stand. The sidebar switches between Active, Shortlisted, Needs a look, Filtered out, Skipped and All leads, and the list can show only high or medium fits. Select a lead to see its details on the right: pay, remote label, skills match with the skills you have and the ones it asks for that you don't list, rank score, the filter notes, strengths and gaps. From there you can open the posting or its Notion row, or **Shortlist** or **Skip** the lead (Undo takes either back). |
| **Applications** | `job_search_tracker.csv` | Read your applications, grouped by status, with details on the right. `/apply`, `/status` and `/outcome` still own this file, so it is read only here. |
| **Drafts** | `cv/main_*`, `cover_letters/cover_*`, `drafts/emails/*` | Read each tailored CV, cover letter and email draft, grouped by company and role. A PDF shows as it will look; `.tex`, `.typ`, `.md`, `.txt` and `.eml` show as text. Mark a draft **Approve** or **Reject** to keep track of what you've checked. |
| **Filters** | `job_filters.json` (see [FILTERS.md](FILTERS.md)) | Change any filter in a form and save. Saving checks the values, writes the file, and re-checks every stored lead, then tells you how many now pass, need a look or are filtered out. Nothing is deleted. |

## Finding your way

The layout follows tools like Linear: a sidebar of views, dense list rows with a status icon, rank bars (filled from the `/rank` score) and a skills-match meter, and a details panel for the row you have selected. On a narrow window the list and the details take turns.

Most things have a key:

| Key | Does |
|---|---|
| `Ctrl K` (`⌘ K` on a Mac) | Open the command menu: jump to any view or act on the selected lead or draft |
| `1` `2` `3` `4` | Leads, Applications, Drafts, Filters |
| `J` / `K` or `↓` / `↑` | Move through the list |
| `Enter` | Open details (on a narrow window) |
| `S` / `X` / `U` | Shortlist, skip, or undo the last decision |
| `O` | Open the posting in a new tab |
| `A` / `R` | Approve or reject the selected draft |
| `/` | Search |
| `Ctrl Enter` | Save filters |
| `?` | Show these keys |
| `Esc` | Close the menu or go back |

## What it changes

Only three things, all files in this folder:

- **Shortlist / Skip** sets `user_decision` (`shortlist` or `skip`) and `user_decision_date` on the lead in `seen_jobs.json`, and with `--source notion` the Decision on its Notion row. `/rank` then ranks shortlisted jobs first, even ones your filters failed, and leaves skipped jobs out (counted as `excluded_by_user`).
- **Save filters** writes `job_filters.json` and re-applies it to stored leads.
- **Approve / Reject** writes `job_scraper/review_marks.json`. It is a note for you; nothing reads it to act.

Both `seen_jobs.json` and `review_marks.json` are gitignored, and so are `job_filters.json` and `drafts/`, so none of your data lands in a public fork.

A change to `seen_jobs.json` waits for nothing: if a scheduled run or a Notion sync is updating it at that moment, the page says so and nothing is written, so neither overwrites the other. Try again when it ends.

## What it never does

It never sends an email, submits an application or contacts a company. The server only listens on `127.0.0.1` and has no code that could send mail. Its only outside requests are to `api.notion.com`, made by `tools/notion_store.py`, and only with `--source notion`. Approving a draft does not send it: sending stays with you.

## How it keeps other pages out

A web page you have open elsewhere could try to talk to a local server, so the dashboard:

- answers only when the address is `127.0.0.1` or `localhost` on its own port, which blocks DNS-rebinding tricks;
- accepts a change only from its own page: each request needs the random token placed in the page when the server starts, a matching `Origin`, and a JSON body;
- serves only draft files matching the patterns above, never anything else in the folder, and never follows a symlink out of it;
- sends a strict Content-Security-Policy, and shows text drafts in a sandbox, so a draft or a job title can never run code in the page.

The page builds everything with `textContent`, never HTML strings, and only links to `http` or `https` addresses.

## Where email drafts go

`drafts/emails/` is the place for drafts of messages to a founder or hiring contact, one file per message, for example `drafts/emails/<company>_<role>_founder.md`. The Drafts view lists whatever is there; nothing in the framework sends them.
