---
name: himalayas-search
version: 1.0.0
description: >
  Search remote job listings on Himalayas (himalayas.app), a worldwide remote-jobs
  board with a documented public API, filtered by the country the candidate lives in,
  seniority and employment type. Trigger phrases: himalayas, remote jobs, remote job
  search, worldwide remote, junior developer remote, remote jobs open to my country.
context: fork
enabled: true  # set to false to keep this portal installed but have /scrape skip it
allowed-tools: Bash(bun run .agents/skills/himalayas-search/cli/src/cli.ts *)
---

# Himalayas Search Skill

Search live remote job listings from Himalayas (himalayas.app) through its documented,
free public Remote Jobs API (`https://himalayas.app/api`). No authentication, no API key,
and **zero runtime dependencies**: it runs with just `bun`.

Every job on Himalayas is remote. What varies is *where the candidate may live*:
`--location DE` returns jobs open to residents of Germany, including worldwide roles.
Most postings are in English and many are contractor roles paid in USD/EUR.

## Commands

### Search job listings

```bash
bun run .agents/skills/himalayas-search/cli/src/cli.ts search [flags]
```

Query syntax: phrase quoting has no effect (quoted, single-quoted and reordered words return the same total); `OR` returns no results, so send one plain term per call.

Key flags:
- `--query <text>` / `-q <text>` — keywords (title, skill or role). English terms match far more postings.
- `--location <country>` / `-l <country>` — country the candidate lives in: ISO code (`DE`) or name (`Germany`). Includes worldwide roles open to that country.
- `--exclude-worldwide` — with `--location`: keep only roles restricted to a list of countries.
- `--worldwide` — only worldwide-friendly roles.
- `--seniority <list>` — `Entry-level`, `Mid-level`, `Senior`, `Manager`, `Director`, `Executive` (comma list).
- `--type <list>` — `Full Time`, `Part Time`, `Contractor`, `Temporary`, `Intern`, `Volunteer`, `Other` (comma list).
- `--sort <order>` — `relevant`, `recent`, `salaryAsc`, `salaryDesc`, `nameAToZ`, `nameZToA`, `jobs`.
- `--ai-training hide|show` — default `hide`: leaves out data-annotation, AI-tutoring and RLHF gig work.
- `--jobage <days>` — updated within N days. Applied **client-side** against `pubDate` (the API has no age parameter; `pubDate` is the last update, not the first posting).
- `--page <n>` — page number (1-indexed, 20 results per page).
- `--limit <n>` / `-n <n>` — cap results emitted (client-side).
- `--format json|table|plain` — default `json`.

Each result carries `id`, `title`, `company`, `location`, `date`, `url`, plus `seniority`,
`employmentType` and `salary` (e.g. `1500-4000 USD monthly`, or `null`). JSON `meta` adds
the API's `totalCount`, an estimate that can be up to a day old.

### Fetch full job detail

```bash
bun run .agents/skills/himalayas-search/cli/src/cli.ts detail <id|url> [--format json|plain]
```

`id` is the search result's `id` (`<companySlug>/<jobSlug>`); its `url`
(`https://himalayas.app/companies/<company>/jobs/<job>`) works too. Returns the full
description as text (paragraphs and list items kept), categories, the date the listing
expires and the apply link. A closed job exits 1 with code `JOB_CLOSED`; anything that is
not a himalayas.app job reference is rejected with `BAD_ID` before any request.

## Usage examples

```bash
# Entry-level developer roles open to residents of Germany
bun run .agents/skills/himalayas-search/cli/src/cli.ts search -q "junior developer" -l DE --seniority Entry-level --format table

# Internships open to India
bun run .agents/skills/himalayas-search/cli/src/cli.ts search -q "developer" -l IN --type Intern --format table

# Automation roles, newest first, updated in the last 14 days
bun run .agents/skills/himalayas-search/cli/src/cli.ts search -q "automation" -l GB --sort recent --jobage 14 --format table

# Roles restricted to a country list that includes Brazil (no worldwide roles)
bun run .agents/skills/himalayas-search/cli/src/cli.ts search -q "developer" -l BR --exclude-worldwide --seniority Entry-level --format table

# Full details for one job (pass the id or url from a search result)
bun run .agents/skills/himalayas-search/cli/src/cli.ts detail concurrences/junior-ai-full-stack-developer --format plain
```

## Output formats

| Format | Best for |
|--------|----------|
| `json` | Default — programmatic use, passing ids to `detail` |
| `table` | Quick human-readable scanning |
| `plain` | Reading a single job's full detail (`detail` command) |

All errors are written to **stderr** as `{ "error": "...", "code": "..." }` and the process exits with code `1`.

## Notes

- Data source is Himalayas' documented public API (`/jobs/api/search` and
  `/jobs/api/companies/<company>/jobs/<job>`), described at `https://himalayas.app/api`
  with an OpenAPI spec at `https://himalayas.app/docs/openapi.json`. See `url-reference.md`.
- Access rules (checked 2026-12-16). The terms page carries no revision date: its "Current as
  of" line shows the day before or the day of the visit (December 10 on 2026-12-11, December 16
  on 2026-12-16), so the check date is what dates the quotes below.
  - `himalayas.app/robots.txt` has `Allow: /` for every user agent and no rule for `/jobs/api`.
    It disallows `/apply`, the HTML search pages (`/jobs?q=` and its localised forms) and
    paginated listing URLs (`/jobs?page=`, `/companies/*?page=` and the like), and declares
    `Content-Signal: search=yes, ai-input=yes, ai-train=yes`. The CLI requests none of those paths.
  - The site terms forbid scraping (clause 30), but clause 30A exempts "use of our public API,
    job feeds and MCP server in line with their published documentation and rate limits", and
    the API terms (`himalayas.app/terms#api`, clause 113) allow "personal and commercial
    integrations". A personal agent "must not collect or republish data in bulk".
  - Clause 113(a): "Every Apply action for a job from Himalayas must use the applicationLink
    supplied by the API. Do not replace it with a direct employer or applicant tracking system
    link." `detail` passes it through unchanged as `applyUrl`.
  - Clause 113(d): "Cache job data where you can, stay within your request limits, and remove
    jobs once they expire." The CLI makes one request per command and keeps no store of its own;
    `detail` reports `applicationDeadline` and exits with `JOB_CLOSED` on an expired job, so a
    caller that saves results should drop them by then.
  - If results are ever shown to others, the API terms also require crediting Himalayas with a
    visible link and not passing the jobs to other job boards, aggregators, Google Jobs or
    LinkedIn Jobs.
  - Requests without a key get a lower rate limit, and search responses are cached for an hour
    or more, so running the same search more often gains nothing. The CLI identifies itself as
    `himalayas-cli/1.0`, makes one request per command and backs off on 429/5xx (honouring
    `Retry-After`, capped at 60s).
- `--location` includes worldwide roles. A job is open to a country when its
  `locationRestrictions` is empty or names that country; long country lists are shortened in
  `location` to the first three countries as the API lists them plus a count
  (`Anguilla, Antigua and Barbuda, Argentina +42`).
- Salaries are often absent and, when present, can be annual, monthly or hourly in USD/EUR/BRL:
  read `salary` together with its currency and period before comparing to a BRL floor.
- `seniority` comes from the board's classification and is sometimes generous (a "Junior"
  title tagged `Mid-level`, or the reverse). Read the description before trusting it.
