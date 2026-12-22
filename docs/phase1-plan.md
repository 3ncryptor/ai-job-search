# Phase 1 plan: core pipeline end to end

Phase 1 makes the fork find internships, score them against your skills, keep
them in Notion and show them in a dashboard you can install as an app. Each part
below lands as its own pull request on this fork, built test-first, and only
after the earlier parts are merged. Nothing here goes upstream; upstream PRs for
the bug fixes are handled separately and only on your go-ahead.

The Gmail fixes (#928 and the one-company sync, upstream PR #983) are on their
own branches and are not repeated here. The LinkedIn pay range (#941) is part 3.

## What already exists

- **Filters** (`tools/job_filters.py`, `FILTERS.md`): region, remote/hybrid/on-site,
  pay floor with currency and period, role type (internship is already a type),
  skills keywords, posting age. `/scrape` labels every posting pass, review or fail.
- **Dashboard** (`tools/dashboard.py`): local only, reads `seen_jobs.json` and the
  tracker, shortlist/skip, drafts, filter editing.
- **`/notion-sync`**: pushes ranked jobs to a Notion database through the Notion
  MCP server. It needs an interactive Claude session and is one-way.
- **Scraping** is a Claude-driven skill (`/scrape`) that calls portal CLIs from
  `.agents/skills/`. The fork has none installed.

## How it runs on a Pro plan

There is no API key, so the work splits in two:

| Step | Runs as | Cost |
|------|---------|------|
| Fetch feeds and portals, dedupe, filters, pay check, baseline fit score, push to Notion | plain Python on a schedule (`launchd` on macOS, `cron` elsewhere) | free |
| Read each job description for required vs nice-to-have skills | `claude -p` headless with your Pro sign-in, only for jobs that passed the filters | your Pro usage |
| Dashboard | local Python server reading Notion | free |

Your laptop has to be on for now. Running fully in the cloud is Phase 3.

## Setup steps (not PRs)

These hold your personal data, so they happen in a private copy, not on this
public fork.

- **Private copy for the real search:** a private repository that pulls from this
  fork. `/setup` writes your profile into tracked files, and the fork is public.
  The fork keeps only the code; your search, CVs and tracker live in the private copy.
- **One-page CV template:** your layout registered with `/add-template` and a page
  limit of 1, so `/apply` stops aiming for the stock two pages.
- **Pro-plan runner:** the schedule and the headless Claude step from part 4,
  switched on in the private copy once part 4 is merged.

## Parts, in build order

### 1. Company job feeds (`tools/company_feeds.py`)

Reads the public job-board endpoints that Greenhouse, Lever and Ashby publish
for career pages (Workable if its public endpoint allows it), for companies on a
watchlist you keep in `job_watchlist.json` (gitignored; `job_watchlist.example.json`
is committed). These are official, need no sign-in, and carry the fields the
filters need: workplace type, employment type and, where the company publishes
it, the pay range. Output matches the contract `scrape_state.py store` already
takes, so dedupe, keys and filter verdicts work unchanged. Each host goes through
`tools/robots_check.py` before the first request. Tests use recorded fixtures;
no test touches the network.

### 2. Internship, location and stipend floor rules (`tools/job_filters.py`)

Mostly configuration, since the filters exist. Two small additions:

- `workplace.onsite_countries`: allow hybrid or on-site when the posting is in a
  listed country (India), not only in a listed city. Today a posting located just
  "Bengaluru" passes only if you list every city.
- If you want separate floors for India roles and roles abroad, a per-country floor
  (`pay.floors`), with `pay.min_amount` as the fallback. No amount is hard-coded;
  the floor lives in your gitignored `job_filters.json`.

`keep_unlisted` stays your choice: a posting with no listed pay is either held for
review or dropped, never applied to on a guess.

### 3. LinkedIn and remote boards (`.agents/skills/`)

- **LinkedIn**: copy the community `linkedin-search` portal and add the pay range
  from the job detail page (#941). LinkedIn's User Agreement forbids automated
  access, which is why the portal ships switched off. It stays off until you turn
  it on, and runs at low volume for personal use only.
- **Himalayas**: the community portal for its documented public remote-jobs API.
- **X**: the official API isn't free and scraping X breaks its terms, so X posts
  come in through an "add a lead" box in the dashboard (part 7), where you paste a
  post's text or link.
- **Indian boards** (Internshala, Cutshort, Instahyre) come after Phase 1, each
  after a robots and terms check.

### 4. Pipeline runner (`tools/pipeline.py`)

One command the schedule calls: `python3 tools/pipeline.py run`. It runs part 1
and the enabled portals, stores results through `scrape_state.py`, applies your
filters, computes the baseline fit score (part 5) and pushes to Notion (part 6).
`python3 tools/pipeline.py enrich` is the Claude step: for jobs that passed the
filters and have no skills reading yet, it calls `claude -p` with a fixed prompt
and JSON output. Every posting goes through `tools/posting_guard.py` first, and the
Claude call gets no tools, so a hostile job description cannot make it do anything.
A `launchd` plist and a `cron` line are documented, not installed for you.

### 5. Fit score (`tools/fit_score.py`)

- Your skills live in `fit_profile.json` (gitignored): skill, level, and aliases.
- A built-in alias table maps spellings to one skill (`pytorch`, `PyTorch`, `torch`).
- **Baseline (free):** finds known skills in the description and scores coverage of
  them. Stored as `fit_score` (0 to 100) with `fit_matched`, `fit_missing` and
  `fit_basis: "keywords"`.
- **With the Claude reading:** required skills weigh more than nice-to-have, and
  `fit_basis` becomes `"jd"`. The score is a skills match, not a reply-odds
  prediction; learning from your replies is Phase 3.
- `/rank`'s `rank_score` stays as is. The fit score is the cheap first pass that
  decides what is worth ranking.

### 6. Notion as the store (`tools/notion_store.py`)

Uses Notion's REST API with an internal integration token, because the MCP
binding behind `/notion-sync` only works inside an interactive session and the
schedule and dashboard have none. Stdlib `urllib`, no new dependency.

- **Token:** `NOTION_TOKEN` in your environment or a gitignored `.env`; never sent
  to the browser, never committed.
- **Database:** the existing "Job Search Pipeline" schema plus Fit score, Matched
  skills, Missing skills, Pay, Pay per month (in your floor currency), Remote label,
  Filter verdict, Decision and Source.
- **Direction:** the pipeline upserts on `Key`, as `/notion-sync` does. The one field
  that flows back is Decision (shortlist or skip), which you set in the dashboard or
  in Notion. Local files stay as a cache so nothing is lost when Notion is
  unreachable. This differs from upstream's strictly one-way rule and stays on the
  fork.
- Page bodies stay write-once, documents never leave your machine, and only job
  data syncs, never your profile.

### 7. Minimum dashboard on Notion, installable from day one

Extends `tools/dashboard.py` rather than starting over.

- `--source notion` reads jobs from Notion through the server, with the local cache
  as the offline fallback. The browser never sees the Notion token.
- Leads view gains the fit meter, pay, matched and missing skills, and a filter for
  verdict and fit. "Add a lead" takes a pasted post or link.
- **Installable (PWA):** a web app manifest, icons, and a service worker that caches
  only the app shell. The page carries a fresh dashboard token on every start, so
  the page itself is fetched network-first and job data is never served stale.
  The page's security policy gains `manifest-src 'self'` and `worker-src 'self'`.
- Installs on your laptop at once (`127.0.0.1` counts as secure). Your phone needs
  HTTPS: the simplest private route is Tailscale Serve from your laptop, which needs
  one new option, a host allowlist, because the server rejects unknown `Host`
  headers today.

## Quality bar for every PR

- Matches the repo's style: stdlib only, a module docstring with usage, `argparse`
  subcommands, atomic writes, UTF-8 safe output, no new runtime dependency.
- Test-first with `unittest` and fixtures; no test touches the network.
- Before opening: the full suite (`python3 -m unittest discover -s tests -t .`),
  `tools/lint_skills.py`, `tools/security_guards.py`, a code review and a security
  review of the diff, and `pyflakes`/`ruff check` run locally without adding config.
- Conventional Commit titles, one concern per PR, no CHANGELOG edits, opened on the
  fork only and never merged by me.

## Questions before the parts that need them

1. **Stipend floor** (before part 2): the amount per month for India roles, and for
   roles abroad if different.
2. **LinkedIn** (before part 3): turn the portal on, knowing it is against
   LinkedIn's terms, or leave it off and rely on company feeds and Himalayas.
3. **Notion** (before part 6): you create an internal integration at
   notion.so/my-integrations, share one parent page with it, and tell me which page.
   I create nothing in your Notion until you say so.
4. **Phone** (before part 7): Tailscale Serve, or laptop-only for Phase 1.
5. **Schedule** (part 4): how often to run while your laptop is on. Every 6 hours is
   the suggested start.
6. **Watchlist** (part 1): the first 20 to 30 companies. I can draft it from YC and
   Indian startups that use Greenhouse, Lever or Ashby.
