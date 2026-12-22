# Himalayas — URL Reference

## Discovery notes

Himalayas documents a free public JSON API at `https://himalayas.app/api` (OpenAPI 3.1:
`https://himalayas.app/docs/openapi.json`; code samples: `github.com/Himalayas-App/remote-jobs-api`).
No HTML parsing is needed. Checked live on 2026-12-07.

No key is required. A free key (sent as `Authorization: Bearer <key>`) raises the limit to
60 requests/minute and 10,000/day; this CLI does not use one. Cached responses do not count,
and responses are cached for an hour or more.

## Endpoints

### Search

```
GET https://himalayas.app/jobs/api/search
```

| Param | Notes |
|---|---|
| `q` | Free text. Quotes have no effect; `OR` is not an operator (returns 0 results). |
| `country` | ISO alpha-2, country name, slug or abbreviation. Includes worldwide roles open to that country. |
| `worldwide` | `true`: only worldwide-friendly roles. |
| `exclude_worldwide` | `true`: with `country`, drop worldwide roles. |
| `ai_training` | `hide` drops data-annotation / AI-tutoring / RLHF gig work. The CLI sends it by default. |
| `seniority` | `Entry-level`, `Mid-level`, `Senior`, `Manager`, `Director`, `Executive` (comma list). |
| `employment_type` | `Full Time`, `Part Time`, `Contractor`, `Temporary`, `Intern`, `Volunteer`, `Other`. |
| `company` | Canonical company slug(s). Not exposed by the CLI. |
| `timezone` | e.g. `-3`, `UTC-3`. Not exposed by the CLI. |
| `sort` | `relevant`, `recent`, `salaryAsc`, `salaryDesc`, `nameAToZ`, `nameZToA`, `jobs`. |
| `page` | 1-based, 20 jobs per page. No cursor on search. Pages can be short before the end. |

There is no posting-age parameter; `--jobage` filters client-side on `pubDate`.

Response: `{ comments, updatedAt, offset, limit, totalCount, jobs: [...] }`. `totalCount`
is an estimate up to a day old. Results can shift between pages; de-duplicate on `guid`.

Job object fields used: `title`, `companyName`, `companySlug`, `employmentType`,
`seniority[]`, `locationRestrictions[]` (empty = worldwide), `timezoneRestrictions[]`,
`minSalary`/`maxSalary`/`currency`/`salaryPeriod`, `categories[]`, `description` (HTML),
`excerpt`, `pubDate` and `expiryDate` (Unix seconds), `applicationLink`, `guid`.

`guid` is the job's canonical page, `https://himalayas.app/companies/<companySlug>/jobs/<jobSlug>`;
the CLI's `id` is `<companySlug>/<jobSlug>` and its `url` is the `guid`.

### One job

```
GET https://himalayas.app/jobs/api/companies/<companySlug>/jobs/<jobSlug>
```

| Status | Meaning |
|---|---|
| 200 | Open. Body `{ "job": { ... } }`, same shape as search. |
| 410 | Closed (body includes `expiryDate`). CLI exits 1 with `JOB_CLOSED`. |
| 404 | No such job. CLI exits 1 with `NOT_FOUND`. |

### Browse feed (not used)

`GET https://himalayas.app/jobs/api?limit=20&cursor=<nextCursor>` — the full unfiltered
feed with cursor pagination. Not needed for keyword search.

## robots.txt (2026-12-07)

`User-Agent: *` — `Allow: /`; disallows `/apply`, HTML search (`/jobs?q=`, `/pt-BR/vagas?q=`,
...) and HTML pagination (`?page=` on listing pages). The API paths are not disallowed.
`Content-Signal: search=yes, ai-input=yes, ai-train=yes`.

## Maintenance

The API is documented and versioned through its `comments` field (e.g. cursor pagination
added 21/08/2026, `companySlug` added 13/03/2026). If search starts failing with
`SEARCH_FAILED` ("no job list"), re-read `https://himalayas.app/api` and the OpenAPI spec.
