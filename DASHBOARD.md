# The dashboard

A small local page for looking through your job search and making quick calls, without typing a slash command for each one.

```bash
python3 tools/dashboard.py --open        # Windows: python tools\dashboard.py --open
```

It opens http://127.0.0.1:8765. Use `--port 8766` if that port is busy. Stop it with Ctrl+C. Python's standard library is all it needs.

## What it shows

| View | Reads | What you can do |
|---|---|---|
| **Leads** | `job_scraper/seen_jobs.json` (written by `/scrape` and `/rank`) | Browse every lead with its filter verdict, remote label, pay and rank score. Leads are grouped by where they stand. The sidebar switches between Active, Shortlisted, Needs a look, Filtered out, Skipped and All leads. Select a lead to see its details on the right: pay, remote label, fit score, the filter notes, strengths and gaps. From there you can open the posting, or **Shortlist** or **Skip** the lead (Undo takes either back). |
| **Applications** | `job_search_tracker.csv` | Read your applications, grouped by status, with details on the right. `/apply`, `/status` and `/outcome` still own this file, so it is read only here. |
| **Drafts** | `cv/main_*`, `cover_letters/cover_*`, `drafts/emails/*` | Read each tailored CV, cover letter and email draft, grouped by company and role. A PDF shows as it will look; `.tex`, `.typ`, `.md`, `.txt` and `.eml` show as text. Mark a draft **Approve** or **Reject** to keep track of what you've checked. |
| **Filters** | `job_filters.json` (see [FILTERS.md](FILTERS.md)) | Change any filter in a form and save. Saving checks the values, writes the file, and re-checks every stored lead, then tells you how many now pass, need a look or are filtered out. Nothing is deleted. |

## Finding your way

The layout follows tools like Linear: a sidebar of views, dense list rows with a status icon and fit bars (filled from the `/rank` score), and a details panel for the row you have selected. On a narrow window the list and the details take turns.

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

- **Shortlist / Skip** sets `user_decision` (`shortlist` or `skip`) and `user_decision_date` on the lead in `seen_jobs.json`. `/rank` then ranks shortlisted jobs first, even ones your filters failed, and leaves skipped jobs out (counted as `excluded_by_user`).
- **Save filters** writes `job_filters.json` and re-applies it to stored leads.
- **Approve / Reject** writes `job_scraper/review_marks.json`. It is a note for you; nothing reads it to act.

Both `seen_jobs.json` and `review_marks.json` are gitignored, and so are `job_filters.json` and `drafts/`, so none of your data lands in a public fork.

## What it never does

It never sends an email, submits an application, contacts a company or calls any outside service. The server only listens on `127.0.0.1`, makes no network requests of its own, and has no code that could send mail. Approving a draft does not send it: sending stays with you.

## How it keeps other pages out

A web page you have open elsewhere could try to talk to a local server, so the dashboard:

- answers only when the address is `127.0.0.1` or `localhost` on its own port, which blocks DNS-rebinding tricks;
- accepts a change only from its own page: each request needs the random token placed in the page when the server starts, a matching `Origin`, and a JSON body;
- serves only draft files matching the patterns above, never anything else in the folder, and never follows a symlink out of it;
- sends a strict Content-Security-Policy, and shows text drafts in a sandbox, so a draft or a job title can never run code in the page.

The page builds everything with `textContent`, never HTML strings, and only links to `http` or `https` addresses.

## Where email drafts go

`drafts/emails/` is the place for drafts of messages to a founder or hiring contact, one file per message, for example `drafts/emails/<company>_<role>_founder.md`. The Drafts view lists whatever is there; nothing in the framework sends them.
