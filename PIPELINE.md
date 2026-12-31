# The scheduled pipeline

`tools/pipeline.py run` does what `/scrape` does without a chat, so it can run on a
schedule while your laptop is on. Plain Python does the searching, deduplicating,
filtering and keyword fit score, which costs nothing. Three optional steps use a model, each
off by default and each through Claude Code with your own sign-in (`claude -p`), so no API key
is involved: a web search for postings the sources don't cover, a ranking of the new jobs the
way `/rank` scores them, and a reading of each new posting for its required skills. They count
against your Claude plan's usage, so each has its own limit per run.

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
here except the `command` of `reading`, `web_search` and `ranking`, which runs Claude Code
with nobody watching and so changes only by hand in the file. It checks your changes the way a run does and saves only what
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
| `web_search.enabled` | Let Claude Code search the web once a run, as one more source ([below](#web-search)) | `false` |
| `web_search.max_results` | Postings the search may bring back | `20` |
| `web_search.timeout_seconds` | How long the search may take | `600` |
| `web_search.command` | How Claude Code is started for the search; the same rules as `reading.command` | `["claude", "-p", "--output-format", "text", "--max-turns", "40"]` |
| `ranking.enabled` | Let Claude Code rank new jobs that passed your filters, as `/rank` does ([below](#ranking)) | `false` |
| `ranking.min_fit_score` | Rank only jobs at or above this keyword score | `0` |
| `ranking.max_per_run` | Jobs a run may rank, best keyword score first | `10` |
| `ranking.timeout_seconds` | How long one ranking may take | `180` |
| `ranking.command` | How Claude Code is started for a ranking; the same rules as `reading.command` | `["claude", "-p", "--output-format", "text", "--max-turns", "1"]` |
| `notion.enabled` | Push new and changed postings to your Notion database after each run ([NOTION_STORE.md](NOTION_STORE.md)) | `false` |
| `notion.include_failed` | Push postings your filters failed too | `false` |
| `tailoring.enabled` | Let Claude Code reword a one-page CV when you build one ([PERSONA_CV.md](PERSONA_CV.md)). Scheduled runs never build CVs | `false` |
| `tailoring.timeout_seconds` | How long one rewording may take | `180` |
| `tailoring.command` | How Claude Code is started for it; the same rules as `reading.command` | `["claude", "-p", "--output-format", "text", "--max-turns", "1"]` |
| `outreach.*` | When cold-email follow-ups are due and a daily cap ([OUTREACH.md](OUTREACH.md)) | `follow_up_after_days` 7, `max_follow_ups` 1, `daily_cap` 10, `referral_apply_anyway_days` 3 |
| `alerts.enabled` | Alert you to strong new jobs after each run ([below](#alerts)) | `false` |
| `alerts.min_score` | Fit score, or Claude rank when there is one, an alerted job needs | `75` |
| `alerts.ntfy_url` | Your ntfy topic, such as `https://ntfy.sh/<a name only you know>`; empty lists alerts on the dashboard only | `""` |

LinkedIn stays off because its terms forbid automated access. Turn it on only for
low-volume personal use. `portals.linkedin-search.enabled` is the switch for scheduled
runs; `/scrape` keeps reading the `enabled` line in the portal's own `SKILL.md`.

## What a run does

1. **Sources.** Your company feeds, then each switched-on portal, once per search and term,
   then the web search when it's on. A source that fails is noted and the rest go on; without
   `bun`, portals are skipped.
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
5. **Rank (optional).** With `ranking.enabled`, the new postings that passed or need a look,
   best keyword score first, up to `ranking.max_per_run` (see [Ranking](#ranking)).
6. **Notion (optional).** With `notion.enabled`, the run brings back decisions you made in
   Notion, then pushes new and changed postings. A row Notion refuses, a Notion error or a
   missing token is noted in the report; the run's own results are already saved.
7. **Alerts (optional).** With `alerts.enabled`, jobs that pass your filters and reach
   `alerts.min_score`, and that you haven't skipped, are alerted once ([below](#alerts)).

Each run writes `job_scraper/last_run.json`: the counts, which sources failed and why, what
the web search found, and any readings or rankings that failed. A run holds an operating-system lock on `job_scraper/pipeline.lock`,
so a second one started meanwhile stops quietly; the lock is freed when a run ends or dies.

## Web search

`/scrape` searches the web for boards that have no portal CLI and for company career pages.
With `web_search.enabled`, a scheduled run does too: one Claude Code call
(`tools/web_search.py`) with a prompt built from your search terms, `jobage_days` and your
filters (where the job can be, role types, your pay floor). It carries nothing else of yours:
no profile, no CV, no files. The search mode on the Filters page decides what it looks for:
`in_my_countries` asks for roles in your countries only, `open_to_me` adds remote roles open
worldwide.

That call may use WebSearch and WebFetch and nothing else: every other tool and every MCP
server is switched off in code (`--strict-mcp-config --allowedTools "WebSearch WebFetch"
--disallowedTools ...`), whatever the settings say, and it runs in an empty folder. The prompt
treats every page as untrusted data and asks for postings Claude opened itself. Its answer is
third-party data like a portal's: each result needs a title, a company and an http(s) link,
every field is checked for type and length, unknown values become null, and a result that
fails is dropped and counted in `last_run.json`. What's left is tagged portal
`claude-search`, source `websearch`, and goes through the dedupe, your filters and the skills
match like any other hit. Nothing is sent or applied to.

## Ranking

The keyword skills match can't tell a required skill from a nice-to-have one. With
`ranking.enabled`, a run asks Claude Code to score its new jobs the way `/rank` does: the four
weighted dimensions of `04-job-evaluation.md` (technical, experience, behavioral, career) and
the location and language gates, one call per job, with no tools (the same hardening as the
reading). The rubric is your own: the scoring section of `04-job-evaluation.md` as `/setup`
filled it in, your skills from `fit_profile.json`, and where your filters keep a job.

Each answer is checked against `/rank`'s result contract (`tools/auto_rank.py`), then all of
them go through `tools/rank_state.py apply`, the same write-back `/rank` uses. A job ranked by
a run is stored exactly as `/rank` would store it (`status` `ranked`, `rank_score`,
`rank_verdict`, `rank_date`, strengths and gaps), so `/rank`, `/apply`, the dashboard's
**Best match** order and the Notion store all read it the same way. `/rank` itself is
unchanged and still ranks anything a run left out.

## Alerts

With `alerts.enabled`, each run lists the strong new jobs in `job_scraper/alerts.json`
(gitignored): a job that passes your filters, has a fit score (or a Claude rank, when it was
ranked) of at least `alerts.min_score`, and that you haven't skipped. Each job is alerted
once. The dashboard shows this week's at the top of Leads.

To get them on your phone, install the free [ntfy](https://ntfy.sh) app, subscribe to a
topic name only you know, and set `alerts.ntfy_url` to `https://ntfy.sh/<that name>`. A run
sends one message with up to five jobs: title, company, score and the posting's link.
Nothing else about you or the job leaves the computer. A send that fails is noted in the
run's report; those jobs still show on the dashboard and go out with the next run, for a week.

