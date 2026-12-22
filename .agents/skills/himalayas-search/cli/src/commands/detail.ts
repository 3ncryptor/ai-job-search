import {
  API_ORIGIN,
  JOB_PATH,
  JobClosedError,
  jsonFetch,
  stripInvisible,
  toDetail,
  writeError,
  type HimalayasJobResponse,
} from "../helpers.js"

export interface DetailOpts {
  id: string
  format: "json" | "plain"
}

const SLUG = /^[a-z0-9-]+$/i

/**
 * Accept the `id` of a search result ("<companySlug>/<jobSlug>") or its `url`
 * (https://himalayas.app/companies/<companySlug>/jobs/<jobSlug>). Anything else -
 * another host, http, extra path segments - is rejected before any request.
 */
export function parseJobRef(input: string): { company: string; job: string } | null {
  let path = input.trim()
  if (/^[a-z]+:/i.test(path)) {
    let url: URL
    try {
      url = new URL(path)
    } catch {
      return null
    }
    if (url.protocol !== "https:" || url.hostname !== "himalayas.app") return null
    const m = url.pathname.match(/^\/companies\/([^/]+)\/jobs\/([^/]+)\/?$/)
    if (!m) return null
    path = `${m[1]}/${m[2]}`
  }
  const parts = path.split("/")
  if (parts.length !== 2 || !SLUG.test(parts[0]) || !SLUG.test(parts[1])) return null
  return { company: parts[0], job: parts[1] }
}

export async function runDetail(opts: DetailOpts): Promise<number> {
  const ref = parseJobRef(opts.id)
  if (!ref) {
    writeError(
      `Expected a search result id ("<company>/<job>") or a https://himalayas.app/companies/<company>/jobs/<job> URL, got "${opts.id}"`,
      "BAD_ID",
    )
    return 1
  }
  try {
    const data = await jsonFetch<HimalayasJobResponse>(`${API_ORIGIN}${JOB_PATH}/${ref.company}/jobs/${ref.job}`)
    if (!data || !data.job) {
      writeError(`Job "${ref.company}/${ref.job}" not found`, "NOT_FOUND")
      return 1
    }
    const job = stripInvisible(toDetail(data.job))
    if (opts.format === "plain") {
      const lines = [
        job.title,
        `${job.company || "—"} · ${job.location || "—"}`,
        `Seniority: ${job.seniority || "—"} · Type: ${job.employmentType || "—"}${job.salary ? ` · Salary: ${job.salary}` : ""}`,
        `Updated: ${job.date || "—"} · Listed until: ${job.applicationDeadline || "—"}`,
        `URL: ${job.url}`,
        `Apply: ${job.applyUrl || "—"}`,
        "",
        job.description || "(no description)",
      ]
      process.stdout.write(lines.join("\n") + "\n")
    } else {
      process.stdout.write(JSON.stringify(job, null, 2) + "\n")
    }
    return 0
  } catch (e) {
    if (e instanceof JobClosedError) {
      writeError(`Job "${ref.company}/${ref.job}" has closed`, "JOB_CLOSED")
      return 1
    }
    writeError(e instanceof Error ? e.message : String(e), "DETAIL_FAILED")
    return 1
  }
}
