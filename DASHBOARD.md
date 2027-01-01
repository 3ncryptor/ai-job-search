# The dashboard

A small local page for looking through your job search and making quick calls, without typing a slash command for each one.

```bash
python3 tools/dashboard.py --open        # Windows: python tools\dashboard.py --open
```

It opens http://127.0.0.1:8765. Use `--port 8766` if that port is busy. Stop it with Ctrl+C. Python's standard library is all it needs.

## Install it as an app

The dashboard is a small web app you can install, so it opens in its own window like any other app. In Chrome or Edge, open it and choose **Install** in the address bar (or the menu's **Install page as app**); in Safari on a Mac, **File > Add to Dock**. `127.0.0.1` counts as a secure address, so this works on your laptop as it is.

The installed app talks to the same server, so the server has to be running for it to show your jobs. It keeps a copy of the page itself, not your data, for when the server is off.

### On your phone

A phone can only install an app from an `https://` address, and the server only listens on your laptop. The simplest private way to give it one is [Tailscale](https://tailscale.com), installed on the laptop and the phone with the same account:

```bash
tailscale serve --bg 8765                                  # https://<laptop>.<tailnet>.ts.net, private to your tailnet
python3 tools/dashboard.py --allow-host <laptop>.<tailnet>.ts.net
```

`--allow-host` lets the server answer to that name as well as `127.0.0.1`; changes are only taken from a page served over `https://` on it. Open `https://<laptop>.<tailnet>.ts.net` on the phone and add it to the home screen (Safari's Share menu, or Chrome's **Install app**). Only devices signed in to your tailnet can reach it, but each one can do everything the page can, so don't share the tailnet, and don't use `tailscale funnel`, which would put the dashboard on the public internet (the server refuses requests that come in through Funnel). The laptop has to be on and the server running.

## Jobs from Notion

```bash
python3 tools/dashboard.py --source notion --open
```

With `--source notion` the Leads view reads your Notion database (set it up as [NOTION_STORE.md](NOTION_STORE.md) says) through the server, so the token never reaches the page. Each lead shows its Notion row, or the copy on this computer where the job changed here since the last sync; a decision you made in Notion shows at once. Leads Notion doesn't have yet, such as ones your filters failed, still show from `seen_jobs.json`, and a row only Notion has shows too, to decide in Notion. Shortlist and Skip write `seen_jobs.json` and the row's Decision together. If Notion is out of reach, the sidebar says so and the page shows the copy on this computer; a decision made then reaches Notion on the next sync. Notion is read at most every 30 seconds; **Reload your files** in the command menu reads it now (at most every 5 seconds, so Notion's request limit stays free for your syncs).

## What it shows

| View | Reads | What you can do |
|---|---|---|
| **Leads** | `job_scraper/seen_jobs.json` (written by `/scrape`, `/rank` and `tools/pipeline.py`), or your Notion database with `--source notion` | Browse every lead with its filter verdict, remote label, pay, skills match ([FIT_SCORE.md](FIT_SCORE.md)) and rank score. Leads are grouped by where they stand. The sidebar switches between Active, Shortlisted, Needs a look, Filtered out, Skipped and All leads, and the list can show only high or medium fits. Inside each group, leads are ordered by **Best match** (Claude's rank score first when there is one, then the skills match), **Highest pay** or **Newest**. Pay is also shown converted to the currency and period of your pay filter (for example rupees a month), using the exchange rates on the Filters page, so leads paid in dollars an hour and rupees a month sort together; a lead that lists no pay sorts last. Select a lead to see its details on the right: pay, remote label, skills match with the skills you have and the ones it asks for that you don't list, rank score, the filter notes, strengths and gaps. From there you can open the posting or its Notion row, or **Shortlist** or **Skip** the lead (Undo takes either back). **Add a lead** takes a posting you found yourself, such as a post on X: paste its link, the role, the company and its text, and it goes through your filters and skills match like a lead the search found. A lead's details also show its company quality and, once you have enough applications logged, your reply odds for its fit band ([FIT_SCORE.md](FIT_SCORE.md)). **Build CV** makes its one-page CV from `persona.json` ([PERSONA_CV.md](PERSONA_CV.md)), **Open CV** shows it, and **Apply** records the lead in your tracker as drafted and opens the posting, where you submit it yourself; **I've submitted it** then marks it applied. Your numbers (leads, passing, shortlisted, CVs, applied, interviews and reply rate, cold emails) run along the top, with this week's strong matches from the alerts under them. |
| **Applications** | `job_search_tracker.csv` | Read your applications, grouped by status, with details on the right. `/apply`, `/status` and `/outcome` still own this file, so it is read only here. |
| **Drafts** | `cv/main_*`, `cover_letters/cover_*`, `drafts/emails/*`, `cv/persona/*/cv.pdf` or `cv.html` | Read each tailored CV, cover letter and email draft, grouped by company and role. A PDF shows as it will look; `.tex`, `.typ`, `.md`, `.txt` and `.eml` show as text. Mark a draft **Approve** or **Reject** to keep track of what you've checked. |
| **Outreach** | `job_scraper/outreach.json` (see [OUTREACH.md](OUTREACH.md)) | Your cold emails, their follow-ups and referral asks, by where they stand. **Copy draft** puts the address, subject and text on your clipboard for your own mail app; then **Mark sent**, **They replied** or **Close**. **Draft due follow-ups** writes the follow-ups that are due. |
| **Filters** | `job_filters.json` (see [FILTERS.md](FILTERS.md)) | Change any filter in a form and save: the search mode (India only or worldwide, see `region.mode` in [FILTERS.md](FILTERS.md)), countries, on-site cities and countries, pay floors (one per country too), role types, skills, posting age and the rest. Saving checks the values, writes the file, and re-checks every stored lead, then tells you how many now pass, need a look or are filtered out. Nothing is deleted. |
| **Search** | `pipeline_settings.json` (see [PIPELINE.md](PIPELINE.md)) | What the scheduled runs look for and where: search terms, how far back, each source on or off (LinkedIn included) and its searches, the fit bands, Claude's web search, Claude's ranking of new jobs, the Claude reading and the Notion sync. Only what differs from the defaults is saved. How Claude Code is started changes only by hand in the file. |
| **Skills** | `fit_profile.json` (see [FIT_SCORE.md](FIT_SCORE.md)) | Your skills, each with a level and your own spellings, and how much each kind of match counts. Saving scores every stored lead again. |
| **Companies** | `job_watchlist.json` (see [COMPANY_FEEDS.md](COMPANY_FEEDS.md)) | The companies whose Greenhouse, Lever or Ashby boards the company feeds read. |

Every settings page checks your changes with the same rules the tools use, and saves nothing when one is wrong; the message says what to fix. A value in the file that breaks a rule shows as it is, so you can fix it on the page. A file that isn't valid JSON is never saved over: the page says so and keeps Save off until you fix or delete it by hand. On Search, **Add a portal** takes a folder name under `.agents/skills/`; it starts switched off until you give it searches. No rule lives in the code: countries, pay floors, sources and scores are all in these files.

## Finding your way

The layout follows tools like Linear: a sidebar of views, dense list rows with a status icon, rank bars (filled from the `/rank` score), the pay in your own currency and a skills-match ring, and a details panel for the row you have selected, with your matched and missing skills as chips. It follows your system's light or dark setting. On a window narrower than about 1180 pixels the list and the details take turns, so titles keep their room. On a phone the sections move to a bar along the bottom of the screen, the lead views and settings pages become tabs under the top bar, each lead shows its company and pay under the title, the fit and order menus open as a sheet from **Display**, **Add a lead** rises from the bottom, and a lead's details fill the screen with Shortlist and Skip held at the bottom, within reach of your thumb. Installed as an app, it keeps clear of the notch and home indicator and colours the status bar to match light or dark mode.

Most things have a key:

| Key | Does |
|---|---|
| `Ctrl K` (`⌘ K` on a Mac) | Open the command menu: jump to any view or act on the selected lead or draft |
| `1` `2` `3` `8` | Leads, Applications, Drafts, Outreach |
| `4` `5` `6` `7` | Filters, Search, Skills, Companies |
| `J` / `K` or `↓` / `↑` | Move through the list |
| `Enter` | Open details (on a narrow window) |
| `S` / `X` / `U` | Shortlist, skip, or undo the last decision |
| `N` | Add a lead (in Leads) |
| `O` | Open the posting in a new tab |
| `A` / `R` | Approve or reject the selected draft |
| `/` | Search |
| `Ctrl Enter` | Save the settings page you're on |
| `?` | Show these keys |
| `Esc` | Close the menu or go back |

## What it changes

Only these things, all files in this folder:

- **Shortlist / Skip** sets `user_decision` (`shortlist` or `skip`) and `user_decision_date` on the lead in `seen_jobs.json`, and with `--source notion` the Decision on its Notion row. `/rank` then ranks shortlisted jobs first, even ones your filters failed, and leaves skipped jobs out (counted as `excluded_by_user`).
- **Add a lead** stores the posting in `seen_jobs.json` through `scrape_state.py store`, as a scheduled run does, marked `source: manual`. The text you paste feeds the filters and skills match and is then dropped, like any posting's.
- **Save filters** writes `job_filters.json` and re-applies it to stored leads.
- **Save** on Search, Skills or Companies writes `pipeline_settings.json`, `fit_profile.json` (and scores stored leads again) or `job_watchlist.json`.
- **Approve / Reject** writes `job_scraper/review_marks.json`. It is a note for you; nothing reads it to act.
- **Build CV** writes `cv/persona/<company>_<role>/` (`cv.json`, `cv.html`, and `cv.pdf` with Typst). **Build with Claude** first rewords it with Claude Code, with no tools, when `tailoring.enabled` is on.
- **Apply** and **I've submitted it** write the lead's row in `job_search_tracker.csv`, as `drafted` and then `applied`.
- **Mark sent**, **They replied**, **Close** and **Draft due follow-ups** write `job_scraper/outreach.json`.
- **Draft cold email** and **Ask for a referral** on a lead ask Claude Code for a draft, check it (see [OUTREACH.md](OUTREACH.md)) and add it to `job_scraper/outreach.json` as a draft. Nothing is sent.

`seen_jobs.json`, `review_marks.json`, `outreach.json`, `alerts.json`, `persona.json`, `cv/persona/`, `job_filters.json`, `pipeline_settings.json`, `fit_profile.json`, `job_watchlist.json` and `drafts/` are all gitignored, so none of your data lands in a public fork.

A change to `seen_jobs.json` waits for nothing: if a scheduled run or a Notion sync is updating it at that moment, the page says so and nothing is written, so neither overwrites the other. Try again when it ends.

## What it never does

It never sends an email, submits an application or contacts a company. The server only listens on `127.0.0.1` and has no code that could send mail. Its only outside requests are to `api.notion.com`, made by `tools/notion_store.py`, and only with `--source notion`, and Claude Code's own when you press **Build with Claude** (started with no tools, as the scheduled runs start it; [PIPELINE.md](PIPELINE.md)). Approving a draft does not send it, Apply only opens the posting, and Copy draft only fills your clipboard: sending and submitting stay with you. The page has no `mailto:` links.

## How it keeps other pages out

A web page you have open elsewhere could try to talk to a local server, so the dashboard:

- answers only when the address is `127.0.0.1` or `localhost` on its own port, or a name you gave with `--allow-host`, which blocks DNS-rebinding tricks;
- accepts a change only from its own page: each request needs the random token placed in the page when the server starts, a matching `Origin`, and a JSON body;
- serves only draft files matching the patterns above, never anything else in the folder, and never follows a symlink out of it;
- sends a strict Content-Security-Policy, and shows text drafts and built CV pages in a sandbox, so a draft or a job title can never run code in the page;
- lets its service worker keep only the page's own files, never `/api/` or your drafts.

The page builds everything with `textContent`, never HTML strings, and only links to `http` or `https` addresses.

## Where email drafts go

`drafts/emails/` is the place for drafts of messages to a founder or hiring contact, one file per message, for example `drafts/emails/<company>_<role>_founder.md`. The Drafts view lists whatever is there; nothing in the framework sends them. Cold emails drafted with `/coldmail` live in the Outreach view instead ([OUTREACH.md](OUTREACH.md)).
