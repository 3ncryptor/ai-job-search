# Job filters

`/scrape` and `/rank` read your own filters from `job_filters.json`, so each user sets their own pay floor, countries and role types instead of hard-coded values. Every new posting gets two labels:

- **A verdict:** `pass` (every active filter is met), `review` (nothing failed, but a filter you asked to hold on could not be checked from the posting), or `fail` (at least one filter is definitely not met).
- **A remote label:** `remote_open` (remote, open worldwide or to one of your countries), `remote_region_locked` (remote, but only for other countries, such as "Remote (US only)"), `hybrid_onsite`, or `unknown` (the posting doesn't say, including a bare "Remote" with no region, which often means remote within the employer's own country). An unknown is held for you to check, never guessed.

Filters never stop a job being stored: a job that fails is still remembered, so it is never fetched again. `/rank` skips `fail` jobs unless you pass `--include-filtered`.

## Set your filters

```bash
python3 tools/job_filters.py init                       # creates job_filters.json from job_filters.example.json
python3 tools/job_filters.py set pay.min_amount=50000 pay.currency=INR region.countries=India
python3 tools/job_filters.py show                       # the filters in effect
```

You can also edit `job_filters.json` by hand. It is gitignored, so your numbers never reach a public fork. With no file at all, only the remote check is on.

## Override for one run

Any setting can be changed for one run with `--set`, without touching the file:

```bash
python3 tools/scrape_state.py store --results jobs.json --set pay.min_amount=100000
python3 tools/job_filters.py check --results jobs.json --set role.types=internship,freelance
```

In Claude Code, say it with the command: `/scrape --filter pay.min_amount=100000` passes the override through to the store step.

After you change your filters, re-apply them to every stored job without fetching anything:

```bash
python3 tools/job_filters.py rescreen --write
```

## Settings

| Setting | What it does | Default |
|---|---|---|
| `region.mode` | `open_to_me`: remote roles must be open worldwide or to one of `region.countries`. `in_my_countries`: remote roles must name one of `region.countries` (a role open to everyone worldwide, or to a whole region such as APAC, fails), for a search such as India only; it needs at least one country. `anywhere`: no region check. Hybrid and on-site roles follow the `workplace` settings in every mode | `open_to_me` |
| `region.countries` | Countries you can work from or for, such as `["India"]`. Region words in a posting ("Europe", "APAC", "EMEA", "LATAM") are matched against them | `[]` |
| `region.allow_region_locked` | Let remote roles limited to other countries pass | `false` |
| `workplace.allow` | Any of `remote`, `hybrid`, `onsite` | `["remote"]` |
| `workplace.onsite_cities` | Cities where hybrid or on-site roles are fine anyway | `[]` |
| `workplace.onsite_countries` | Countries where hybrid or on-site roles are fine anywhere, such as `["India"]`. A location that names only a big hiring city ("Pune", "Gurugram") counts for its country | `[]` |
| `workplace.city_countries` | More cities a location may name without its country, such as `{"Mysuru": "India"}`, added to the built-in list of big hiring cities | `{}` |
| `timezone.home_utc_offset` | Your UTC offset, such as `5.5` | `null` (off) |
| `timezone.work_hours` | Your working hours, `[start, end]` | `[9, 17]` |
| `timezone.min_overlap_hours` | Fewest shared working hours with the posting's stated time zone | `0` (off) |
| `pay.min_amount` | Your pay floor, in `pay.currency` per `pay.period`. The top of a posting's range is compared | `null` (off) |
| `pay.currency` | Your home currency; posted pay in any listed currency is converted to it | `USD` |
| `pay.period` | `hour`, `day`, `week`, `month` or `year` | `month` |
| `pay.floors_by_country` | A different floor for postings in a country, in the same currency and period, such as `{"India": 30000}`. A posting counts as in a country when its location or remote limit names it; `pay.min_amount` covers the rest. A posting naming several gets the lowest of their floors | `{}` |
| `pay.quality_exception_at` | Company quality (0 to 100, below) at which a job under your floor is held for review instead of failed, so a strong company isn't lost to the floor alone. It is never passed: you weigh it | `null` (off) |
| `pay.keep_unlisted` | Let postings that list no pay pass. `false` filters them out, or holds them for review if `"pay"` is in `review_when_unknown` | `true` |
| `pay.rates_to_usd` | Value of one unit of each currency in US dollars. Approximate; edit them to today's rates | a short table |
| `role.types` | Any of `internship`, `freelance`, `contract`, `part_time`, `full_time` | `[]` (any) |
| `role.min_duration_months`, `role.max_duration_months` | Internship or contract length | `null` (off) |
| `company.yc_only` | Only Y Combinator companies | `false` |
| `company.stages` | Any of `pre_seed`, `seed`, `series_a`, `series_b`, `series_c`, `growth`, `public` | `[]` (any) |
| `company.tiers` | Your own rating of companies you know, by name: `top`, `strong`, `known` or `weak`, such as `{"Google": "top"}` | `{}` |
| `skills.keywords`, `skills.min_matches` | Your skills, and how many a posting must mention | `[]`, `0` (off) |
| `posting.max_age_days` | Drop postings older than this | `null` (off) |
| `apply.methods` | `form`, `email` or both | `[]` (any) |
| `review_when_unknown` | Filters whose "not stated" holds a job for review instead of letting it through | `["region"]` |

## Company quality against pay

Each job's company gets a rough quality score from 0 to 100: your `company.tiers`
rating when you gave one (top 90, strong 75, known 55, weak 25), otherwise the
stage the posting states (pre-seed 30 up to growth or public 70) plus 15 for YC
backing, and no score when nothing is known. The dashboard shows it on each lead
and can sort by it. With `pay.quality_exception_at` set, a job below your floor
from a company at or above that score is held for review with the reason, so
₹20k at a company you rate `top` reaches you to weigh, while ₹20k at an unknown
one still fails. It never turns a failed job into a pass.

## How a posting is read

The tool reads facts from the posting once, when `/scrape` stores it: the workplace type and any country limit from the location and text, the pay range, currency and period, stated time zones, the role type and duration, YC or funding stage, how to apply, the posting date, and the words used. Those facts are stored with the entry as `filter_facts` (the full description is not stored), which is what lets `rescreen` apply new filters later.

Everything is pattern matching on what the posting says, and a posting is untrusted text: nothing in it is followed as an instruction, and a filter only ever labels a job. Read a `review` job yourself before you decide.
