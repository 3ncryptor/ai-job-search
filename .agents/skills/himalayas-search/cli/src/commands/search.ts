import {
  API_ORIGIN,
  SEARCH_PATH,
  jsonFetch,
  stripInvisible,
  toCard,
  writeError,
  type HimalayasSearchResponse,
  type JobCard,
} from "../helpers.js"

export interface SearchOpts {
  query?: string
  location?: string // country: ISO alpha-2, name, slug or abbreviation
  seniority?: string // comma list: Entry-level, Mid-level, Senior, Manager, Director, Executive
  type?: string // comma list: Full Time, Part Time, Contractor, Temporary, Intern, Volunteer, Other
  worldwide?: boolean
  excludeWorldwide?: boolean
  sort?: string
  aiTraining?: "hide" | "show"
  jobage?: number
  page: number
  limit?: number
  format: "json" | "table" | "plain"
}

export const SORTS = ["relevant", "recent", "salaryAsc", "salaryDesc", "nameAToZ", "nameZToA", "jobs"]

export function buildUrl(opts: SearchOpts): string {
  const params = new URLSearchParams()
  if (opts.query) params.set("q", opts.query)
  if (opts.location) params.set("country", opts.location)
  if (opts.seniority) params.set("seniority", opts.seniority)
  if (opts.type) params.set("employment_type", opts.type)
  if (opts.worldwide) params.set("worldwide", "true")
  if (opts.excludeWorldwide) params.set("exclude_worldwide", "true")
  if (opts.sort) params.set("sort", opts.sort)
  if (opts.aiTraining !== "show") params.set("ai_training", "hide")
  if (opts.page > 1) params.set("page", String(opts.page))
  return `${API_ORIGIN}${SEARCH_PATH}?${params.toString()}`
}

/** The API has no posting-age parameter, so jobage is applied client-side against pubDate (last update). */
function withinJobage(card: JobCard, days: number | undefined): boolean {
  if (!days || days <= 0 || days >= 9999) return true
  if (!card.date) return true
  const posted = new Date(card.date).getTime()
  if (isNaN(posted)) return true
  return posted >= Date.now() - days * 86400 * 1000
}

function renderTable(cards: JobCard[]): string {
  if (cards.length === 0) return "No results."
  const rows = cards.map((c) => {
    const title = (c.title || "").slice(0, 40).padEnd(40)
    const company = (c.company || "—").slice(0, 22).padEnd(22)
    const loc = (c.location || "—").slice(0, 24).padEnd(24)
    const level = (c.seniority || "—").slice(0, 14).padEnd(14)
    const date = (c.date || "—").slice(0, 10)
    return `${title} ${company} ${loc} ${level} ${date}  ${c.id}`
  })
  const header =
    "TITLE".padEnd(40) + " " + "COMPANY".padEnd(22) + " " + "LOCATION".padEnd(24) + " " + "SENIORITY".padEnd(14) + " DATE        ID"
  return [header, "-".repeat(header.length), ...rows].join("\n")
}

export async function runSearch(opts: SearchOpts): Promise<number> {
  try {
    const data = await jsonFetch<HimalayasSearchResponse>(buildUrl(opts))
    // A 404 on the search endpoint means the API moved, not "no matches" - fail loudly.
    if (!data || !Array.isArray(data.jobs)) {
      throw new Error(`Search endpoint returned no job list (${API_ORIGIN}${SEARCH_PATH}); the Himalayas API may have changed`)
    }
    let cards = stripInvisible(data.jobs.map(toCard)).filter((c) => withinJobage(c, opts.jobage))
    if (opts.limit !== undefined && opts.limit >= 0) cards = cards.slice(0, opts.limit)

    if (opts.format === "table") {
      process.stdout.write(renderTable(cards) + "\n")
    } else if (opts.format === "plain") {
      process.stdout.write(
        cards
          .map(
            (c) =>
              `${c.title}\n  ${c.company || "—"} · ${c.location || "—"} · ${c.seniority || "—"} · ${c.date || "—"}` +
              `${c.salary ? `\n  salary: ${c.salary}` : ""}\n  id: ${c.id}\n  ${c.url}`,
          )
          .join("\n\n") + "\n",
      )
    } else {
      const meta = { count: cards.length, page: opts.page, totalCount: typeof data.totalCount === "number" ? data.totalCount : null }
      process.stdout.write(JSON.stringify({ meta, results: cards }, null, 2) + "\n")
    }
    return 0
  } catch (e) {
    writeError(e instanceof Error ? e.message : String(e), "SEARCH_FAILED")
    return 1
  }
}
