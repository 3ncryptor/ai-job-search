<p align="center">
  <img src="assets/readme/fork/desktop-light.webp" width="100%" alt="The job search dashboard: leads grouped by status, each with its pay in rupees a month, a skills-match ring and the date, and the selected lead's details on the right.">
</p>

<h1 align="center">AI Job Search</h1>

<p align="center">
  <b>Find well-paid internships, filter them by your own rules, and review them from your phone.</b><br>
  An extended fork of <a href="https://github.com/ai-job-search-dev/ai-job-search">ai-job-search</a>, the Claude Code job application framework.
</p>

<p align="center">
  <a href="https://github.com/3ncryptor/ai-job-search/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/3ncryptor/ai-job-search/ci.yml?branch=master&style=for-the-badge&label=CI" alt="CI"></a>
  <img src="https://img.shields.io/badge/Python-3.10_to_3.14-2f6f73?style=for-the-badge" alt="Python 3.10 to 3.14">
  <a href="https://claude.com/claude-code"><img src="https://img.shields.io/badge/Built_on-Claude_Code-f4b52e?style=for-the-badge" alt="Built on Claude Code"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-5e6ad2?style=for-the-badge" alt="MIT license"></a>
</p>

<p align="center">
  <a href="#what-this-fork-adds">What it adds</a> · <a href="#quick-start">Quick start</a> · <a href="#how-it-works">How it works</a> · <a href="#documentation">Docs</a> · <a href="#credits">Credits</a>
</p>

---

The original framework is excellent at the second half of a job search: Claude reads a posting, judges the fit and drafts a tailored CV and cover letter. It is thinner on the first half, finding the right roles in the first place, and it has no sources for India.

This fork builds that first half. It pulls postings from company job boards, Himalayas and LinkedIn, screens them against rules you set (country, workplace, a stipend floor in any currency), scores each one against your skills, and keeps the result in Notion and a dashboard you can install on your phone. Every original command still works, and nothing is ever sent or applied for without you.

## What this fork adds

<table>
  <tr>
    <td width="46%"><img src="assets/readme/fork/phone-list.webp" width="400" alt="The dashboard on a phone: leads as two-line cards with company and pay, tabs for lead views and a bar of sections along the bottom."></td>
    <td>
      <h3>A dashboard, on any screen</h3>
      <p><b>Linear-style, keyboard first, installable as an app</b></p>
      <p>Browse leads grouped by where they stand, shortlist or skip them, add one you found yourself, and preview drafted CVs and emails. On a phone it becomes its own layout, with a bottom bar and sheets within reach of your thumb. Light and dark mode follow your system.</p>
    </td>
  </tr>
  <tr>
    <td width="46%"><img src="assets/readme/fork/desktop-filters.webp" width="400" alt="The Filters page: search mode, countries, workplace rules and pay floors, each as an editable field."></td>
    <td>
      <h3>Your rules, not hardcoded ones</h3>
      <p><b>Filters, sources and skills, all editable from the dashboard</b></p>
      <p>Choose India only or remote worldwide, which workplaces are fine where, and a minimum stipend per country. Pay listed hourly, yearly or in LPA is converted to a monthly figure in your currency, so every lead can be sorted by pay.</p>
    </td>
  </tr>
  <tr>
    <td width="46%"><img src="assets/readme/fork/phone-detail.webp" width="400" alt="A lead's details on a phone: status, pay, skills match and rank, with Shortlist and Skip held at the bottom."></td>
    <td>
      <h3>A score for every posting</h3>
      <p><b>Skills matched, skills missing, and a rank from Claude</b></p>
      <p>Each posting gets a 0 to 100 skills match that weighs how well you know a skill and whether the posting requires it. Claude Code can also rank new postings the way <code>/rank</code> does, headless on your own Claude plan.</p>
    </td>
  </tr>
</table>

<sub>Screenshots use made-up companies and data.</sub>

### Feature by feature

- **Company job boards.** Reads Greenhouse, Lever and Ashby boards for the companies on your watchlist, checking each host's robots.txt first. [COMPANY_FEEDS.md](COMPANY_FEEDS.md)
- **Himalayas and LinkedIn portals.** Remote roles from Himalayas' public API, and LinkedIn with its pay range ([upstream #941](https://github.com/ai-job-search-dev/ai-job-search/issues/941)). LinkedIn ships switched off, because its terms forbid automated access.
- **Your own filters.** Region modes, workplace rules by city or country, pay floors per country, and a hold for review when a posting doesn't say. [FILTERS.md](FILTERS.md)
- **Fit score.** A skills match from your own profile, with levels and aliases. [FIT_SCORE.md](FIT_SCORE.md)
- **Scheduled runs.** Find, deduplicate, filter and score without a chat, on cron or launchd. Claude Code's web search and ranking can join each run, capped per run and off by default. [PIPELINE.md](PIPELINE.md)
- **Notion as the store.** Every run syncs to a Notion database, and a Shortlist or Skip you set in Notion comes back. [NOTION_STORE.md](NOTION_STORE.md)
- **The dashboard.** Leads, applications, drafts and every setting, served from your own machine, installable on your phone over Tailscale. [DASHBOARD.md](DASHBOARD.md)

### How it's built

- **Same standards as upstream.** Python standard library only, no runtime dependencies, and the upstream security guards on every commit.
- **Tested.** Nearly 300 new tests, for 1,542 in all, run in CI on Python 3.10 to 3.14, plus Bun tests for each portal.
- **Safe by default.** The dashboard listens on 127.0.0.1 only, every write needs a per-start token, its pages run under a strict Content Security Policy, and every value from a posting is set as text, never as HTML.
- **No API key needed.** The Claude steps run through `claude -p` on a Claude Pro plan.

<details>
<summary><b>More screenshots</b></summary>
<br>

<table>
  <tr>
    <td width="66%" valign="top"><img src="assets/readme/fork/desktop-dark.webp" alt="The dashboard in dark mode."><p align="center"><sub>Dark mode</sub></p></td>
    <td width="34%" valign="top"><img src="assets/readme/fork/phone-display.webp" alt="The Display sheet on a phone: fit and order options as large rows."><p align="center"><sub>The Display sheet on a phone</sub></p></td>
  </tr>
</table>

</details>

## Quick start

You need [Python](https://www.python.org/) 3.10 or newer, [Bun](https://bun.sh) for the Himalayas and LinkedIn portals, and [Claude Code](https://claude.com/claude-code) for the Claude steps. Claude Code has no free tier: it needs a Claude Pro, Max or Team plan, or API credits.

### 1. Fork and clone

```bash
gh repo fork 3ncryptor/ai-job-search --clone
cd ai-job-search
```

> [!IMPORTANT]
> **A fork of a public repository is always public**, and `/setup` writes your personal data (name, contact details, employment history, salary expectations) into tracked files. To run your own search, start from a private copy instead, as [SETUP.md section 8](SETUP.md#8-pulling-upstream-updates-into-your-fork) shows.

### 2. Run the tests

```bash
python3 -m unittest discover -s tests -t .
```

### 3. Set your rules and run a search

```bash
cp job_filters.example.json job_filters.json
cp fit_profile.example.json fit_profile.json
cp job_watchlist.example.json job_watchlist.json
python3 tools/pipeline.py init      # creates pipeline_settings.json; add your search terms there
python3 tools/pipeline.py run       # one run: find, filter and score
```

### 4. Open the dashboard

```bash
python3 tools/dashboard.py --open   # http://127.0.0.1:8765
```

Every rule from step 3 can be changed from the dashboard's settings pages. For your profile, tailored CVs and the rest of the original workflow, open Claude Code in the folder and run `/setup`, as the [framework guide](FRAMEWORK.md#quick-start) explains.

## How it works

```mermaid
flowchart LR
    A[Company boards<br>Himalayas · LinkedIn<br>Claude web search] --> B[Deduplicate]
    B --> C[Your filters]
    C --> D[Fit score]
    D --> E[Claude ranking<br>optional]
    E --> F[(Notion and<br>seen_jobs.json)]
    F --> G[Dashboard]
    G -->|Shortlist| H["/apply: tailored CV<br>and cover letter"]
```

A run never applies, emails or submits anything. Shortlisting a lead only marks it, so `/rank` puts it first when you run it.

## Good to know

- **It runs on your machine.** The scheduled run and the dashboard need your laptop on. Phone access goes through your own Tailscale network, never the public internet.
- **The Claude steps use your plan's limits.** Web search and ranking are off until you switch them on, and each has a cap per run.
- **LinkedIn is off by default.** Its terms forbid automated access, so keep it to low-volume personal use if you switch it on.
- **Upstream updates still merge.** Every original command is kept, and the original guide lives on as [FRAMEWORK.md](FRAMEWORK.md), so the fork stays in step with upstream.

## Documentation

| Guide | What it covers |
| --- | --- |
| [FRAMEWORK.md](FRAMEWORK.md) | The original framework: setup, every slash command, how `/apply` works, customization |
| [SETUP.md](SETUP.md) | Full setup, LaTeX, a private copy and pulling upstream updates |
| [DASHBOARD.md](DASHBOARD.md) | The dashboard, keyboard shortcuts, installing it on a phone |
| [PIPELINE.md](PIPELINE.md) | Scheduled runs and their settings |
| [FILTERS.md](FILTERS.md) | Every filter rule |
| [FIT_SCORE.md](FIT_SCORE.md) | How the skills match is scored |
| [COMPANY_FEEDS.md](COMPANY_FEEDS.md) | Reading company job boards |
| [NOTION_STORE.md](NOTION_STORE.md) | Notion as the store |

## Credits

This project is a fork of **[ai-job-search](https://github.com/ai-job-search-dev/ai-job-search)** by Mads Lorentzen and the ai-job-search contributors. The framework itself is theirs: the profile setup, `/scrape`, `/rank`, the drafter and reviewer behind `/apply`, `/outcome`, `/gmail-sync`, `/interview` and the LaTeX templates.

The additions described above are by [Aryan Vibhuti](https://github.com/3ncryptor). Two Gmail sync fixes come from Esteban Bautista's upstream pull request [#983](https://github.com/ai-job-search-dev/ai-job-search/pull/983).

Released under the [MIT licence](LICENSE), with the original copyright notice kept.

<p align="center"><sub>An independent project, not affiliated with or endorsed by Anthropic.</sub></p>
