#!/usr/bin/env bun
// Self-contained CLI for searching remote jobs on Himalayas (himalayas.app) through its
// documented public Remote Jobs API. No external CLI framework, so it runs anywhere
// `bun` is available with zero install beyond the repo clone.

import { runSearch, SORTS, type SearchOpts } from "./commands/search.js"
import { runDetail, type DetailOpts } from "./commands/detail.js"
import { writeError } from "./helpers.js"

interface Flags {
  _: string[]
  [k: string]: string | boolean | string[]
}

const BOOLEAN_FLAGS = new Set(["worldwide", "exclude-worldwide", "help", "h"])

function parseFlags(argv: string[]): Flags {
  const flags: Flags = { _: [] }
  const alias: Record<string, string> = { q: "query", l: "location", n: "limit" }
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i]
    if (a.startsWith("-")) {
      const key = alias[a.replace(/^-+/, "")] ?? a.replace(/^-+/, "")
      const next = argv[i + 1]
      if (BOOLEAN_FLAGS.has(key) || next === undefined || next.startsWith("-")) {
        flags[key] = true
      } else {
        flags[key] = next
        i++
      }
    } else {
      ;(flags._ as string[]).push(a)
    }
  }
  return flags
}

const HELP = `himalayas-cli — search remote jobs on Himalayas (himalayas.app, worldwide)

USAGE
  bun run src/cli.ts search [flags]
  bun run src/cli.ts detail <id|url> [--format json|plain]

SEARCH FLAGS
  --query, -q <text>       Keywords (job title, skill, or role).
  --location, -l <country> Country the candidate lives in: ISO code ("DE") or name ("Germany").
                           Includes worldwide roles open to that country.
  --exclude-worldwide      With --location: drop worldwide roles, keep country-restricted ones.
  --worldwide              Only worldwide-friendly roles.
  --seniority <list>       Entry-level, Mid-level, Senior, Manager, Director, Executive (comma list).
  --type <list>            Full Time, Part Time, Contractor, Temporary, Intern, Volunteer, Other.
  --sort <order>           relevant | recent | salaryAsc | salaryDesc | nameAToZ | nameZToA | jobs.
  --ai-training <mode>     hide (default) | show. Hide drops data-annotation/AI-tutoring gig work.
  --jobage <days>          Updated within N days. Applied client-side against pubDate.
  --page <n>               1-indexed page (20 results/page). Default 1.
  --limit, -n <n>          Cap results emitted (client-side).
  --format <fmt>           json (default) | table | plain.

EXAMPLES
  bun run src/cli.ts search -q "junior developer" -l DE --seniority Entry-level --format table
  bun run src/cli.ts search -q "developer" -l IN --type Intern --format table
  bun run src/cli.ts search -q "automation" -l GB --sort recent --jobage 14 --format table
  bun run src/cli.ts detail devsu/junior-semi-senior-developers-fully-automated-process-8262431768 --format plain
`

// Flags each command accepts. Anything else is an error, never silently ignored.
const KNOWN_FLAGS: Record<string, Set<string>> = {
  search: new Set([
    "query",
    "location",
    "exclude-worldwide",
    "worldwide",
    "seniority",
    "type",
    "sort",
    "ai-training",
    "jobage",
    "page",
    "limit",
    "format",
    "help",
    "h",
  ]),
  detail: new Set(["format", "help", "h"]),
}

function badArg(error: string): number {
  writeError(error, "BAD_ARG")
  return 1
}

async function main(): Promise<number> {
  const flags = parseFlags(process.argv.slice(2))
  const cmd = (flags._ as string[])[0]

  if (!cmd || flags.help || flags.h) {
    process.stdout.write(HELP)
    return cmd ? 0 : 1
  }

  const known = KNOWN_FLAGS[cmd]
  if (known) {
    for (const key of Object.keys(flags)) {
      if (key === "_" || known.has(key)) continue
      writeError(`unknown flag --${key} for '${cmd}' - flags are never silently ignored; see --help for supported flags`, "UNKNOWN_FLAG")
      return 1
    }
  }

  const positionals = flags._ as string[]

  if (cmd === "search") {
    if (positionals.length > 1) {
      return badArg(`'search' takes no positional arguments, got "${positionals.slice(1).join(" ")}" - use --query <text>`)
    }
    const ints: Record<string, number | undefined> = {}
    for (const name of ["jobage", "page", "limit"]) {
      if (flags[name] === undefined) continue
      const raw = flags[name]
      const val = typeof raw === "string" && /^\d+$/.test(raw) ? parseInt(raw, 10) : NaN
      if (isNaN(val)) return badArg(`--${name} must be a non-negative number, got "${raw}"`)
      ints[name] = val
    }
    for (const name of ["query", "location", "seniority", "type", "sort", "ai-training", "format"]) {
      if (flags[name] === true) return badArg(`--${name} requires a value`)
    }
    if (typeof flags.sort === "string" && !SORTS.includes(flags.sort)) {
      return badArg(`--sort must be one of ${SORTS.join(", ")}, got "${flags.sort}"`)
    }
    const ai = flags["ai-training"]
    if (ai !== undefined && ai !== "hide" && ai !== "show") return badArg(`--ai-training must be hide or show, got "${ai}"`)
    const fmt = typeof flags.format === "string" ? flags.format : "json"
    if (!["json", "table", "plain"].includes(fmt)) return badArg(`--format must be json, table or plain, got "${fmt}"`)

    const str = (v: unknown) => (typeof v === "string" ? v : undefined)
    const opts: SearchOpts = {
      query: str(flags.query),
      location: str(flags.location),
      seniority: str(flags.seniority),
      type: str(flags.type),
      sort: str(flags.sort),
      worldwide: flags.worldwide === true,
      excludeWorldwide: flags["exclude-worldwide"] === true,
      aiTraining: ai === "show" ? "show" : "hide",
      jobage: ints.jobage,
      page: Math.max(1, ints.page ?? 1),
      limit: ints.limit,
      format: fmt as SearchOpts["format"],
    }
    return runSearch(opts)
  }

  if (cmd === "detail") {
    if (positionals.length > 2) {
      return badArg(`'detail' takes one identifier, got ${positionals.length - 1}: "${positionals.slice(1).join(" ")}"`)
    }
    const id = positionals[1]
    if (!id) {
      writeError("detail requires a job <id> or <url> from a search result", "NO_ID")
      return 1
    }
    if (flags.format === true) return badArg("--format requires a value")
    const fmt = typeof flags.format === "string" ? flags.format : "json"
    if (fmt !== "json" && fmt !== "plain") return badArg(`--format must be json or plain for detail, got "${fmt}"`)
    const opts: DetailOpts = { id, format: fmt }
    return runDetail(opts)
  }

  writeError(`Unknown command "${cmd}"`, "BAD_CMD")
  return 1
}

main().then((code) => process.exit(code))
