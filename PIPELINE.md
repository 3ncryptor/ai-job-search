# The scheduled pipeline

`tools/pipeline.py run` does what `/scrape` does without a chat, so it can run on a
schedule while your laptop is on. Plain Python does the searching, deduplicating,
filtering and keyword fit score, which costs nothing. The one step that needs a model,
reading each new posting for its required skills, is off by default and uses Claude Code
with your own sign-in (`claude -p`), so no API key is involved.

Nothing in a run sends an email, submits an application or posts anything.

## Set it up

```bash
python3 tools/pipeline.py init        # creates pipeline_settings.json (gitignored)
python3 tools/pipeline.py check       # settings valid? bun and claude found?
python3 tools/pipeline.py run --dry-run
python3 tools/pipeline.py run
python3 tools/pipeline.py schedule --every-hours 6
```

`schedule` prints a cron line and a macOS launchd file for a regular run, every 1, 2, 3, 4,
6, 8, 12 or 24 hours (divisors of 24, so the runs stay evenly spaced). It installs
nothing; you add the one you want. A run only happens while the laptop is awake.

The pipeline also reads your other settings files when they exist: `job_filters.json`
(`FILTERS.md`), `job_watchlist.json` (`COMPANY_FEEDS.md`) and `fit_profile.json`
(`FIT_SCORE.md`).

## Settings

Your `pipeline_settings.json` only needs what you change; anything left out keeps its
default. The dashboard's **Search** page (`DASHBOARD.md`) shows and changes every setting
here except `reading.command`, which runs Claude Code with nobody watching and so changes
only by hand in the file. It checks your changes the way a run does and saves only what
differs from the defaults.

| Setting | Meaning | Default |
|---------|---------|---------|
| `queries` | Search terms, sent to every source, such as `["intern", "machine learning"]` | `[]` (no term) |
| `jobage_days` | Postings from the last this many days | `14` |
| `company_feeds.enabled` | Read the boards on your watchlist | `true` |
| `portals.<name>.enabled` | Run that portal from `.agents/skills/` | Himalayas on, LinkedIn off |
| `portals.<name>.searches` | One object per search; each key becomes the portal's own flag. Himalayas takes `location`, `type`, `seniority`, `sort`, `worldwide`, `exclude_worldwide`; LinkedIn takes `location` (required) and `remote` | Himalayas `[{"type": "Intern"}]`, LinkedIn `[{"location": "Remote"}]` |
| `limit_per_search` | Results kept per portal search | `20` |
| `max_details_per_run` | Portal `detail` requests a run may make, for new postings only. Postings past the limit wait, unstored, for the next run | `30` |
| `fit_bands` | Fit score at or above which a posting's quick fit is `high` or `medium` | `{"high": 70, "medium": 40}` |
| `reading.enabled` | Let Claude Code read new postings that passed your filters | `false` |
| `reading.min_fit_score` | Read only postings at or above this keyword score | `0` |
| `reading.max_per_run` | Readings a run may do | `15` |
| `reading.timeout_seconds` | How long one reading may take | `180` |
| `reading.command` | How Claude Code is started. It must be the `claude` command and may not change its permissions, tools or settings | `["claude", "-p", "--output-format", "text", "--max-turns", "1"]` |
| `notion.enabled` | Push new and changed postings to your Notion database after each run ([NOTION_STORE.md](NOTION_STORE.md)) | `false` |
| `notion.include_failed` | Push postings your filters failed too | `false` |

LinkedIn stays off because its terms forbid automated access. Turn it on only for
low-volume personal use. `portals.linkedin-search.enabled` is the switch for scheduled
runs; `/scrape` keeps reading the `enabled` line in the portal's own `SKILL.md`.

## What a run does

1. **Sources.** Your company feeds, then each switched-on portal, once per search and term.
   A source that fails is noted and the rest go on; without `bun`, portals are skipped.
2. **Deduplicate.** Against `job_scraper/seen_jobs.json` and your tracker, as `/scrape` does.
   A portal's `detail` (for the description and pay) is fetched only for new postings.
3. **Store.** Through `scrape_state.py store`: your filters label every posting, and a
   keyword fit score is added when `fit_profile.json` exists.
4. **Read (optional).** For new postings that passed or need a look, up to
   `reading.max_per_run`: the posting text goes through `tools/posting_guard.py`, then to
   Claude Code in an empty folder, with every tool and MCP server switched off in code
   (`--strict-mcp-config --disallowedTools ...`, added whatever the settings say) and a fixed
   prompt that treats the posting as data. A Claude Code too old for those flags fails the
   call, so the reading is skipped rather than run without them. Its answer is
   checked before it changes the fit score's basis to `jd`. A bad answer leaves the keyword
   score in place and is listed in the run's report.
5. **Notion (optional).** With `notion.enabled`, the run brings back decisions you made in
   Notion, then pushes new and changed postings. A row Notion refuses, a Notion error or a
   missing token is noted in the report; the run's own results are already saved.

Each run writes `job_scraper/last_run.json`: the counts, which sources failed and why, and
any readings that failed. A run holds an operating-system lock on `job_scraper/pipeline.lock`,
so a second one started meanwhile stops quietly; the lock is freed when a run ends or dies.
