<p align="center">
  <img src="assets/readme/fork/leads.webp" width="100%" alt="The job search dashboard in dark mode: leads grouped by status, each with its workplace, pay in rupees a month, a skills-match ring and the date, and the selected lead's details on the right.">
</p>

<h1 align="center">AI Job Search</h1>

<p align="center">
  <b>Find well-paid internships from many sources, screen them by your own rules, and review them from your phone, with a light worker doing the rest in the background.</b><br>
  An extended fork of <a href="https://github.com/ai-job-search-dev/ai-job-search">ai-job-search</a>, the Claude Code job application framework.
</p>

<p align="center">
  <a href="https://github.com/3ncryptor/ai-job-search/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/3ncryptor/ai-job-search/ci.yml?branch=master&style=for-the-badge&label=CI" alt="CI"></a>
  <img src="https://img.shields.io/badge/Python-3.10_to_3.14-2f6f73?style=for-the-badge" alt="Python 3.10 to 3.14">
  <img src="https://img.shields.io/badge/Tests-1%2C813-3f8f5f?style=for-the-badge" alt="1,813 tests">
  <a href="https://claude.com/claude-code"><img src="https://img.shields.io/badge/Built_on-Claude_Code-f4b52e?style=for-the-badge" alt="Built on Claude Code"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-5e6ad2?style=for-the-badge" alt="MIT license"></a>
</p>

<p align="center">
  <a href="#how-it-works">How it works</a> · <a href="#the-problem">The problem</a> · <a href="#the-product">The product</a> · <a href="#requirements">Requirements</a> · <a href="#how-its-built">How it's built</a> · <a href="#setup">Setup</a> · <a href="#running-it-in-the-background">Background and cloud</a> · <a href="#credits">Credits</a>
</p>

---

The original framework is very good at the second half of a job search: Claude reads a posting, judges the fit and drafts a tailored CV and cover letter. This fork builds the first half. It finds postings on company job boards, Himalayas and LinkedIn, screens each one against rules you set, scores it against your skills, and puts the result in a dashboard you can install on your phone. A small worker keeps it running in the background, on your laptop, a VPS, GitHub Actions or a Claude cloud environment, and the same dashboard can be hosted on Vercel behind a password. Every original command still works, and nothing is ever sent or applied for without you.

## How it works

```mermaid
flowchart TB
    subgraph SRC["1 · Sources"]
        direction LR
        CF["Company boards<br/>Greenhouse · Lever · Ashby"]
        PT["Job portals<br/>Himalayas · LinkedIn"]
        WS["Claude web search<br/>optional"]
    end

    subgraph RUN["2 · pipeline.py run · plain Python, no model"]
        direction LR
        DT["Fetch each posting's details"] --> DD["Drop repeats and<br/>jobs already applied to"]
        DD --> FL["Your filters<br/>region · workplace · pay floor"]
        FL --> FS["Skills match, 0 to 100"]
    end

    subgraph AI["3 · Claude Code, headless · optional"]
        direction LR
        RD["Read each new posting<br/>for its required skills"] --> RK["Rank it the way<br/>/rank does"]
    end

    ST[("4 · seen_jobs.json")]
    NO[("Notion database")]
    DB["5 · Dashboard<br/>dashboard.py on 127.0.0.1"]
    YOU["Laptop browser, or the<br/>app on your phone"]
    UP["6 · One-page CV · Apply · Reach out<br/>and the original /rank · /apply · /outcome"]
    WK["7 · Worker · make up<br/>laptop · VPS · Actions · Claude cloud"]
    VC["Hosted dashboard<br/>Vercel, behind a password"]

    CF & PT & WS --> DT
    FS --> ST
    ST --> RD
    RK --> ST
    ST <-->|sync| NO
    ST --> DB
    DB <--> YOU
    ST --> UP
    NO <-->|queued CVs and drafts| WK
    VC <-->|decisions and requests| NO
```

One run, step by step:

1. **Sources.** `company_feeds.py` reads the public boards of the companies on your watchlist, after checking each host's `robots.txt`. The Himalayas and LinkedIn portals are small Bun command-line tools. If you switch it on, one Claude Code call also searches the web for postings these sources miss.
2. **Screening, in plain Python.** `pipeline.py` fetches each posting's full details and drops any job seen before or already applied to. `job_filters.py` checks where the job can be done and what it pays, converting hourly, yearly or LPA pay to a monthly figure in your currency. `fit_score.py` matches the posting's text against your skills. All of this is free and needs no model.
3. **Claude steps, if you want them.** Claude Code runs headless (`claude -p`) on your own plan, with no API key. It can read each new posting for its required skills and rank it with the same rubric as `/rank`. Each step is off until you switch it on, and each has a cap per run.
4. **Storage.** Every lead lands in `job_scraper/seen_jobs.json` with its filter verdict, notes and scores. With a Notion token set, `notion_store.py` syncs the same rows to a Notion database, and a Shortlist or Skip you set in Notion comes back.
5. **Review.** `dashboard.py` serves the dashboard on your own machine. You shortlist, skip, undo, add a lead you found yourself and change every setting there. It installs as an app on your phone over your own Tailscale network.
6. **Apply.** On a lead, `persona_cv.py` builds a one-page CV from your persona (your facts and public GitHub projects), with any Claude rewording checked line by line against them. **Apply** records the lead in your tracker and opens the posting for you to submit. **Reach out** drafts a cold email, or a referral ask to someone you name or someone Claude finds on the company's own pages or GitHub, with one follow-up a week later, for you to send yourself. Projects are picked per role from a memory that ranks them P0 to P3. A shortlisted lead also goes first when you run the original `/rank`, and `/apply` still drafts a full CV and cover letter. Nothing ever applies, emails or submits for you.

7. **Background.** `worker.py` checks your Notion database every 15 minutes (you can change it) for rows where you pressed Build CV or Reach out, does the work, writes the result back to the row, and runs steps 1 to 4 once a day. It idles at about 28 MB. Because Notion is the queue, the dashboard can live on Vercel while the worker runs anywhere.

## The problem

I was looking for remote internships open worldwide, or on-site and hybrid roles in India, and they had to pay at least a set stipend. The original framework handled the writing well, but finding the roles was the slow part, for four reasons:

- **The roles were spread out.** Good ones sat on company career pages, remote job boards and LinkedIn, and the framework had no Indian sources.
- **Most of them didn't fit.** Many "remote" roles were open to one country only, and many paid far below what I needed. I only found out after reading each posting in full.
- **The pay couldn't be compared.** One posting gave dollars an hour, another lakhs a year, another rupees a month, and some gave nothing.
- **It only ran in a chat.** Every search meant opening Claude Code at my desk and running `/scrape` by hand, and there was nothing to check from my phone.

## The product

A personal job search assistant that runs on your laptop. It finds postings on a schedule, sets aside the ones that break your rules, scores the rest against your skills and keeps them in one list. You open that list on your laptop or phone, sort it by pay or by fit, and shortlist the few worth applying to. For each one it builds a one-page CV from your own facts and public GitHub projects, and Apply records it in your tracker and opens the posting for you to submit. Cold emails and their follow-ups are drafted for you to send from your own mail. The original framework's commands still write a full application with you.

It is built for one person searching for themselves, not for recruiters or bulk applying. It stays a fork, so improvements to the original framework keep merging in.

<p align="center">
  <img src="assets/readme/fork/phones.webp" width="92%" alt="Three phone screens in dark mode: the Active lead list, one lead's details with Shortlist and Skip at the bottom, and the Display sheet for filtering by fit and ordering by pay.">
</p>

<p align="center"><sub>On a phone: the lead list, one lead with Shortlist and Skip in reach of your thumb, and the Display sheet. All screenshots use made-up companies and data.</sub></p>

## Requirements

These are the requirements I set for the fork before writing it, and how each one is met.

| # | Requirement | How it's met |
| --- | --- | --- |
| 1 | Find roles from more places than the original | Company boards (Greenhouse, Lever, Ashby), Himalayas, LinkedIn, optional Claude web search, and leads you add by hand |
| 2 | No rule hardcoded: countries, pay floors and sources are mine to set | Every setting is a gitignored JSON file, editable from the dashboard's Filters, Search, Skills and Companies pages |
| 3 | Remote roles worldwide, but on-site and hybrid only where I can go | Three region modes, plus workplace rules by city and country |
| 4 | Never show me a role that pays below my floor | A minimum per country, with pay converted to one currency a month. A posting that lists no pay is kept, unless you choose to hold or drop it |
| 5 | A clear fit signal on every lead | A 0 to 100 skills match with your levels and aliases, plus an optional rank from Claude |
| 6 | Search in the background, with no chat | A worker started with `make up`, or on a VPS, GitHub Actions or a Claude cloud environment; `pipeline.py run` on cron still works |
| 7 | Use it from my phone | An installable web app with its own phone layout, served privately over Tailscale or hosted on Vercel behind a password |
| 8 | Notion as the store | Two-way sync with a Notion database |
| 9 | Nothing sent, posted or applied for without me | No step in a run sends anything, and the dashboard only marks leads |
| 10 | No API key, only a Claude Pro plan | Claude steps run through `claude -p` with your own sign-in |
| 11 | Every original command keeps working | The fork only adds. Every upstream command and its tests are kept |
| 12 | Code a maintainer would merge | Standard-library Python, the upstream security guards, and tests on every Python from 3.10 to 3.14 and on Windows |
| 13 | A one-page CV per role, from my public projects only | `persona_cv.py` picks the 3 best projects per role, checks every line against your facts and measures the page |
| 14 | A background worker that doesn't eat up my machine | About 28 MB idle, a memory cap where the platform allows one, checks every 15 or 30 minutes, and `make now` to run one at once |
| 15 | One command to set up, test and deploy | `make setup`, `make test-mac` and `make deploy` |

## How it's built

| Part | Built with | Where |
| --- | --- | --- |
| Pipeline, filters, fit score, Notion sync | Python 3.10+, standard library only | `tools/pipeline.py`, `tools/job_filters.py`, `tools/fit_score.py`, `tools/notion_store.py` |
| Company board reader | Python `urllib`, with a `robots.txt` check per host | `tools/company_feeds.py`, `tools/robots_check.py` |
| Job portals | TypeScript on Bun | `.agents/skills/himalayas-search/`, `.agents/skills/linkedin-search/` |
| Claude steps | Claude Code headless (`claude -p`) | `tools/web_search.py`, `tools/auto_rank.py` |
| Dashboard server | Python `http.server` | `tools/dashboard.py` |
| Dashboard app | Plain JavaScript and CSS with no framework, a service worker and a web manifest | `tools/dashboard/` |
| CVs and outreach | Python, Typst for the one-page layout, Claude Code for the wording | `tools/persona_cv.py`, `tools/project_memory.py`, `tools/outreach_draft.py` |
| Background worker | Python, with a launchd agent or systemd unit | `tools/worker.py`, `.github/workflows/worker.yml`, `deploy/` |
| Hosted dashboard | Vercel's Python runtime, a password and a signed cookie, Notion only | `tools/hosted.py`, `tools/vercel_build.py`, `vercel/` |
| Setup and deploy | A Makefile over small Python scripts | `Makefile`, `tools/doctor.py`, `tools/deploy.py` |
| Tests and CI | `unittest`, `bun test`, GitHub Actions | `tests/`, `.github/workflows/ci.yml` |

Design decisions worth knowing:

- **No runtime dependencies.** Like the original, the Python side uses only the standard library, so a fresh clone needs nothing installed but Bun for the two portals.
- **Free by default.** Finding, filtering and scoring are plain Python. Only the optional Claude steps use your plan, each with a cap per run.
- **Safe by default.** The dashboard listens on 127.0.0.1 and checks each request's Host and Origin. Every write needs a token made fresh each time it starts. Pages run under a strict Content Security Policy, and every value from a posting is set as text, never as HTML. The service worker caches only the app shell, never job data.
- **Polite to job sites.** Board reads check `robots.txt` first and follow redirects only to the same host. LinkedIn ships switched off, because its terms forbid automated access.
- **A store you can rebuild.** Each posting has a stable key, so a repeat run updates a lead instead of adding it twice. Saving new filters or skills re-checks every stored lead without deleting any.
- **Tested.** 568 new tests, for 1,813 in all, run on Python 3.10 to 3.14, plus Bun tests and type checks for each portal.

<details>
<summary><b>More screenshots</b></summary>
<br>

| | |
| --- | --- |
| <img src="assets/readme/fork/filters.webp" alt="The Filters page: search mode, your countries, workplace rules and the cities and countries where hybrid or on-site work is fine."> | <img src="assets/readme/fork/search.webp" alt="The Search page: search terms, how far back to look, and switches for each source."> |
| **Filters.** Where a job can be and what it must pay. | **Search.** What to look for and which sources to use. |
| <img src="assets/readme/fork/skills.webp" alt="The Skills page: each skill with its level and aliases, and the weights for how matches count."> | <img src="assets/readme/fork/applications.webp" alt="The Applications page: applications grouped by interviewing, applied and closed, with the selected one's details."> |
| **Skills.** Your skills and levels, for the fit score. | **Applications.** Read from the original framework's tracker. |

</details>

## Setup

### What you need

| Tool | Needed for |
| --- | --- |
| [Python](https://www.python.org/) 3.10 or newer | Everything |
| [Bun](https://bun.sh) | The Himalayas and LinkedIn portals |
| [Claude Code](https://claude.com/claude-code) | Only the Claude steps and the original commands. It needs a Claude Pro, Max or Team plan, or API credits |
| [Tailscale](https://tailscale.com) | Only to use the dashboard on your phone |

### 1. Fork and clone

```bash
gh repo fork 3ncryptor/ai-job-search --clone
cd ai-job-search
```

> [!IMPORTANT]
> **A fork of a public repository is always public**, and `/setup` writes your personal data (name, contact details, employment history, salary expectations) into tracked files. To run your own search, start from a private copy instead, as [SETUP.md section 8](SETUP.md#8-pulling-upstream-updates-into-your-fork) shows.

On a Mac, two commands do steps 2 and 3 and check the rest, so you can skip to step 4:

```bash
make setup      # installs uv, Bun and Typst with Homebrew if missing, the portal tools, and your settings files
make test-mac   # the checks only your machine can do: job sources, Claude, Notion and Typst
```

`make` alone lists the other commands (`make dashboard`, `make dry-run`, `make run`, `make sync`, `make check`).

### 2. Install the portal tools

```bash
python3 tools/install_portal_clis.py
```

This installs the Himalayas and LinkedIn tools with Bun, with install scripts switched off.

### 3. Create your settings file

```bash
python3 tools/pipeline.py init
```

This creates `pipeline_settings.json`. Like every settings file here, it is gitignored, so your rules never reach GitHub.

### 4. Set your rules in the dashboard

```bash
python3 tools/dashboard.py --open
```

The dashboard opens at http://127.0.0.1:8765. Fill in its four settings pages and save each one:

- **Search:** your search terms and which sources to use.
- **Filters:** your countries, where remote, hybrid and on-site work is fine, and your pay floor.
- **Skills:** each skill, with how well you know it.
- **Companies:** the companies whose job boards you want read.

### 5. Run your first search

```bash
python3 tools/pipeline.py check          # are the settings valid, and are bun and claude found?
python3 tools/pipeline.py run --dry-run  # finds postings, but stores nothing
python3 tools/pipeline.py run
```

The new leads show up in the dashboard when you reload it.

### 6. Run it on a schedule

```bash
python3 tools/pipeline.py schedule --every-hours 6
```

This prints a cron line and a macOS launchd file, and installs nothing. Add the one for your system. The worker in the next section does the same and also answers the dashboard's Build CV and Reach out buttons, so most people want that instead.

<details>
<summary><b>Optional: your phone, the Claude steps, Notion and the CV side</b></summary>
<br>

- **Your phone.** With Tailscale on your laptop and phone, run `tailscale serve --bg 8765`, open the address it prints on your phone and add it to the home screen. [DASHBOARD.md](DASHBOARD.md) has the details.
- **The Claude steps.** Switch on web search, reading or ranking on the dashboard's Search page. They run through Claude Code on your own plan. [PIPELINE.md](PIPELINE.md) covers the caps.
- **Notion.** Set `NOTION_TOKEN`, then follow [NOTION_STORE.md](NOTION_STORE.md) to create the database and switch on the sync.
- **One-page CVs.** Run `python3 tools/persona.py init`, fill `persona.json` with your own facts, then `python3 tools/persona.py github --user <your GitHub name> --write` to bring in your public projects. Each lead's **Build CV** then works ([PERSONA_CV.md](PERSONA_CV.md)).
- **The CV side.** Open Claude Code in the folder and run `/setup` to build your profile. After that, `/apply` writes a tailored CV and cover letter. The [framework guide](FRAMEWORK.md#quick-start) walks through it.

</details>

<details>
<summary><b>If something goes wrong</b></summary>
<br>

| What you see | What to do |
| --- | --- |
| `no settings at ... pipeline_settings.json` | Run `python3 tools/pipeline.py init` |
| `cannot listen on 127.0.0.1:8765` | Another app has the port. Run `python3 tools/dashboard.py --open --port 8766` |
| `pipeline.py check` says bun is missing | Install [Bun](https://bun.sh), then run step 2 again |
| `pipeline.py check` says claude is missing | This only matters for the Claude steps. Install Claude Code and sign in |
| A source reports a `robots.txt` error | That site asks crawlers to stay away, so the run skips it |
| Leads you expected are missing | Open **Filtered out** in the dashboard. Each lead there says which rule it broke |

To check the code itself, run the test suite with `python3 -m unittest discover -s tests -t .`

</details>

## Running it in the background

The worker works like `docker compose up` and `down`:

```bash
make up                 # start the worker; it checks Notion every 15 minutes
make up INTERVAL=30     # check every 30 minutes instead
make up ALWAYS=1        # a LaunchAgent that starts again at login and after a crash
make now                # one check straight away (make instant does the same; SEARCH=1 runs the search too)
make status             # is it running, and when it last checked
make down               # stop it
```

`make deploy` asks where the worker should run and prints the steps that are yours to take:

| Mode | How it runs | Memory |
| --- | --- | --- |
| Laptop | `make up` as above | About 28 MB idle. macOS can't cap a LaunchAgent, so it restarts itself past 256 MB |
| VPS | A systemd unit with `MemoryMax=256M` and half a CPU at most | About 28 MB idle, with a hard cap |
| GitHub Actions | `.github/workflows/worker.yml`, once a day and when you start it. Needs a **private** copy and a `claude setup-token` token saved as a secret | A fresh runner for each run, gone after |
| Claude cloud | A Claude Code cloud environment on a schedule, set up by `deploy/claude-cloud-setup.sh` | The session's own, gone after |

`make deploy MODE=vercel` lists the steps for the hosted dashboard and `make vercel` deploys it. It asks for a password, keeps you signed in for 12 hours, and reads and writes only Notion: Shortlist and Skip set the row's decision, and Build CV and Reach out queue the work for your worker. The settings pages stay on your laptop. [CLOUD.md](CLOUD.md) has the details for every mode.

## Good to know

- **It runs on your machine by default.** The worker and the local dashboard need your laptop on. Phone access goes through your own Tailscale network, unless you choose to host the dashboard on Vercel, where a password guards it.
- **GitHub Actions needs a private copy.** Actions logs and files on a public repository are public, so the worker refuses to run there. A fork of a public repository is always public.
- **The Claude steps use your plan's limits.** They are off until you switch them on, and each has a cap per run.
- **LinkedIn is off by default.** Its terms forbid automated access, so keep it to low-volume personal use if you switch it on.
- **Upstream updates still merge.** The original guide lives on as [FRAMEWORK.md](FRAMEWORK.md). When an upstream change touches this README, keep the fork's version.

## Documentation

| Guide | What it covers |
| --- | --- |
| [FRAMEWORK.md](FRAMEWORK.md) | The original framework: setup, every slash command, how `/apply` works, customization |
| [SETUP.md](SETUP.md) | Full setup, LaTeX, a private copy and pulling upstream updates |
| [DASHBOARD.md](DASHBOARD.md) | The dashboard, keyboard shortcuts, installing it on a phone |
| [PIPELINE.md](PIPELINE.md) | Scheduled runs and their settings |
| [CLOUD.md](CLOUD.md) | The background worker, its four places to run and the hosted dashboard |
| [FILTERS.md](FILTERS.md) | Every filter rule |
| [FIT_SCORE.md](FIT_SCORE.md) | How the skills match is scored |
| [COMPANY_FEEDS.md](COMPANY_FEEDS.md) | Reading company job boards |
| [NOTION_STORE.md](NOTION_STORE.md) | Notion as the store |
| [PERSONA_CV.md](PERSONA_CV.md) | Your persona, one-page CVs per job, and one-tap Apply |
| [CV_PIPELINE.md](CV_PIPELINE.md) | How a CV gets built, step by step: picking projects, rewording, the claim check and the layout check |
| [OUTREACH.md](OUTREACH.md) | Cold emails, follow-ups and referral asks, drafts you send yourself |
| [SHEETS.md](SHEETS.md) | An optional one-way copy to Google Sheets |

## Credits

This project is a fork of **[ai-job-search](https://github.com/ai-job-search-dev/ai-job-search)** by Mads Lorentzen and the ai-job-search contributors. The framework itself is theirs: the profile setup, `/scrape`, `/rank`, the drafter and reviewer behind `/apply`, `/outcome`, `/gmail-sync`, `/interview` and the LaTeX templates.

The additions described above are by [Aryan Vibhuti](https://github.com/3ncryptor). Two Gmail sync fixes come from Esteban Bautista's upstream pull request [#983](https://github.com/ai-job-search-dev/ai-job-search/pull/983).

Released under the [MIT licence](LICENSE), with the original copyright notice kept.

<p align="center"><sub>An independent project, not affiliated with or endorsed by Anthropic.</sub></p>
