# himalayas-cli

CLI for searching remote jobs on [Himalayas](https://himalayas.app) through its documented
public Remote Jobs API, filtered by the country the candidate lives in, seniority and
employment type.

**Data source**: `https://himalayas.app/jobs/api/search` and `/jobs/api/companies/<company>/jobs/<job>`.
**Authentication**: None required.
**Dependencies**: None (plain `bun` + `fetch`). `bun install` is optional and only pulls dev type defs.

## Installation

```bash
cd .agents/skills/himalayas-search/cli
bun install   # optional — only installs TypeScript dev types
```

## Commands

| Command | Description |
|---------|-------------|
| `search` | Search remote job listings (`--location DE` for jobs open to residents of Germany) |
| `detail` | Fetch full detail for one job by search `id` or `url` |

`search` accepts `--format json|table|plain` (default `json`); `detail` accepts `--format json|plain`.
Run `bun run src/cli.ts --help` for every flag.

## Examples

```bash
bun run src/cli.ts search -q "junior developer" -l DE --seniority Entry-level --format table
bun run src/cli.ts detail concurrences/junior-ai-full-stack-developer --format plain
```

## Tests

```bash
bun run typecheck
bun run test
```

The tests are network-free: they replay saved responses from `tests/fixtures/` over a
loopback server and block every other request.
