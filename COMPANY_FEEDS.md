# Company feeds

`tools/company_feeds.py` reads the job boards of companies you pick, straight from
the board software they use for their careers page. Greenhouse, Lever and Ashby each
publish a public JSON API for that purpose, so no sign-in or scraping is involved, and
the postings are the company's own rather than a job board's copy.

The boards also give fields that search pages often leave out, and your filters
(`FILTERS.md`) read them as they are:

| Field | Greenhouse | Lever | Ashby |
|-------|------------|-------|-------|
| Posting date | `first_published` when given | `createdAt` | `publishedAt` |
| Remote, hybrid or on-site | from the text only | `workplaceType` | `workplaceType`, `isRemote` |
| Internship, full-time, ... | from the text only | the commitment category | `employmentType` |
| Pay range | per posting, through `detail` | `salaryRange` | the salary part of `compensation` |

Greenhouse's `updated_at` changes on every edit, so it is never taken as the posting
date: a Greenhouse posting without `first_published` has `date: null`.

## Set up your watchlist

```bash
python3 tools/company_feeds.py init
```

This copies `job_watchlist.example.json` to `job_watchlist.json`, which is gitignored.
Add one entry per company, here or on the dashboard's **Companies** page (`DASHBOARD.md`):

```json
{
  "companies": [
    {"name": "Acme", "ats": "greenhouse", "slug": "acme"},
    {"name": "Globex", "ats": "lever", "slug": "globex"},
    {"name": "Initech", "ats": "ashby", "slug": "initech"}
  ]
}
```

The `ats` and `slug` come from the address of the company's job board:

| The careers page links to | `ats` | `slug` |
|---------------------------|-------|--------|
| `job-boards.greenhouse.io/acme` or `boards.greenhouse.io/acme` | `greenhouse` | `acme` |
| `jobs.lever.co/globex` | `lever` | `globex` |
| `jobs.eu.lever.co/globex` | `lever`, plus `"region": "eu"` (only Lever takes a region) | `globex` |
| `jobs.ashbyhq.com/initech` | `ashby` | `initech` |

A company whose careers page uses other software (Workday, its own site) can't be read
this way; `/scrape`'s portals and web search still cover it.

## Use it

`/scrape` runs it for you when `job_watchlist.json` exists. You can also run it yourself:

```bash
python3 tools/company_feeds.py search --query intern --jobage 14 --format table
python3 tools/company_feeds.py search --company acme
python3 tools/company_feeds.py detail greenhouse:acme:4001
```

| Flag | Meaning |
|------|---------|
| `--query`, `-q` | Every word must appear in the title or team as a whole word (a plural counts, so `intern` finds "Interns" but not "Internal"). Repeat it for more terms: a posting matching any one term is kept, and its `matched_terms` says which. Quotes and `OR` are not needed. |
| `--jobage <days>` | Posted within that many days. Postings with no date are kept for your own check. |
| `--company <name or slug>` | Read one board only. |
| `--page <n>`, `--limit <n>` | Page through the results, newest first. `--page` needs `--limit`. |
| `--format json\|table\|plain` | `json` (the default) is the shape `/scrape` reads. |
| `--watchlist <path>` | Another watchlist file. |

Output follows the portal contract in `.claude/commands/add-portal.md`: `{"meta": {"count",
"page", "skipped"}, "results": [...]}`, where each result has `id`, `title`, `company`,
`location`, `date` and `url`, plus `workplace_type`, `employment_type`, `salary`,
`description`, `team` and `ats`. `meta.skipped` lists boards that could not be read, with
the reason.

`detail` takes a result's `id` (`greenhouse:acme:4001`) or its posting URL. The id is the
safer handle, because a Greenhouse posting's `url` is often a page on the company's own site.
For Greenhouse it adds the pay range, which the board gives only per posting. Errors go to stderr as `{"error", "code"}` with exit code 1.

## What it does and doesn't do

- It sends GET requests to three hosts only: `boards-api.greenhouse.io`, `api.lever.co`
  (or `api.eu.lever.co`) and `api.ashbyhq.com`. A slug can't change that, because it must
  be a plain board name, and a redirect to another host is refused.
- Each request path is checked against that host's robots.txt first, with
  `tools/robots_check.py`. A refusal skips the board and says why.
- It identifies itself as `company-feeds-cli/1.0`, retries a rate limit, server error or dropped
  connection with backoff (six attempts and two minutes per board at most, honouring a `Retry-After`
  of up to 60 seconds). A redirect is followed only on the same host and only where robots.txt allows., and treats a missing board as "not found".
- Descriptions are reduced to the text a reader of the posting sees, by
  `tools/posting_guard.py`. A posting that hid text from its reader carries the gate's
  verdict in a `posting_guard` field.
- A posting's `id` must be a plain board id and its `url` a clean https link (on the board's
  own host for Lever and Ashby); anything else is dropped or replaced by the posting's page on
  the board, because a later `detail` call and the reader both use them. Titles, locations and
  teams are capped at 300 characters.
- It writes nothing except `job_watchlist.json` on `init` (the dashboard's Companies page also
  writes it, when you save), and only when that file
  doesn't exist yet.
