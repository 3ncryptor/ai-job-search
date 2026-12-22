// Data source: Himalayas' documented public Remote Jobs API (https://himalayas.app/api).
// No key required for low volume; JSON in, JSON out, so no HTML page parsing - only the
// job description field carries HTML, and it goes through visibleHtml before use.

export const API_ORIGIN = "https://himalayas.app"
export const SEARCH_PATH = "/jobs/api/search"
export const JOB_PATH = "/jobs/api/companies"

export function writeError(error: string, code: string): void {
  process.stderr.write(JSON.stringify({ error, code }) + "\n")
}

const UA = "Mozilla/5.0 (compatible; himalayas-cli/1.0)"

/** Thrown when the API answers 410 Gone: the job has closed. */
export class JobClosedError extends Error {}

/**
 * GET JSON with exponential backoff and jitter on 429/5xx (honouring Retry-After
 * when sent). Returns null on a 404; throws JobClosedError on a 410; throws on
 * any 3xx instead of following it.
 */
export async function jsonFetch<T>(url: string): Promise<T | null> {
  const maxRetries = 6
  let delay = 500
  for (let attempt = 0; attempt <= maxRetries; attempt++) {
    const response = await fetch(url, {
      headers: { "User-Agent": UA, Accept: "application/json" },
      // A redirect could carry the request off himalayas.app, which defeats
      // pinning the origin; refuse it instead of following.
      redirect: "manual",
      signal: AbortSignal.timeout(15000),
    })
    if (response.status >= 300 && response.status < 400) {
      throw new Error(`Himalayas API redirected (${response.status}); refusing to leave ${API_ORIGIN}`)
    }
    if (response.status === 429 || response.status >= 500) {
      if (attempt === maxRetries) {
        throw new Error(`Request failed: ${response.status} ${response.statusText}`)
      }
      const retryAfter = Number(response.headers.get("Retry-After"))
      const wait = retryAfter > 0 ? Math.min(retryAfter * 1000, 60000) : delay + Math.floor(Math.random() * 500)
      await new Promise((r) => setTimeout(r, wait))
      delay = Math.min(delay * 2, 8000)
      continue
    }
    if (response.status === 404) return null
    if (response.status === 410) throw new JobClosedError("The job has closed (HTTP 410)")
    if (!response.ok) {
      throw new Error(`Request failed: ${response.status} ${response.statusText}`)
    }
    return (await response.json()) as T
  }
  throw new Error("Request failed after max retries")
}

export interface HimalayasRawJob {
  title: string
  excerpt?: string | null
  companyName: string | null
  companySlug?: string | null
  employmentType?: string | null
  minSalary?: number | null
  maxSalary?: number | null
  salaryPeriod?: string | null
  currency?: string | null
  seniority?: string[] | null
  locationRestrictions?: string[] | null
  timezoneRestrictions?: number[] | null
  categories?: string[] | null
  description?: string | null
  pubDate?: number | null
  expiryDate?: number | null
  applicationLink?: string | null
  guid: string
}

export interface HimalayasSearchResponse {
  totalCount?: number
  jobs: HimalayasRawJob[]
}

export interface HimalayasJobResponse {
  job: HimalayasRawJob
}

export interface JobCard {
  id: string
  title: string
  company: string | null
  location: string | null
  date: string | null
  url: string
  seniority: string | null
  employmentType: string | null
  salary: string | null
}

export interface JobDetail extends JobCard {
  description: string | null
  categories: string[]
  applicationDeadline: string | null
  applyUrl: string | null
}

/**
 * Convert a Unicode code point to a string. Uses `fromCodePoint` (not
 * `fromCharCode`) so supplementary-plane code points (e.g. emoji, U+1F600)
 * decode correctly, and drops out-of-range values instead of throwing.
 */
function numericEntity(cp: number): string {
  return cp >= 0 && cp <= 0x10ffff ? String.fromCodePoint(cp) : ""
}

// Null-prototype map: a lookup like NAMED_ENTITIES["constructor"] must not walk
// into Object.prototype and expand to native function source.
const NAMED_ENTITIES: Record<string, string> = Object.assign(Object.create(null), {
  amp: "&",
  lt: "<",
  gt: ">",
  quot: '"',
  apos: "'",
  nbsp: " ",
  ensp: "\u2002",
  emsp: "\u2003",
  thinsp: "\u2009",
  lsquo: "\u2018",
  rsquo: "\u2019",
  ldquo: "\u201c",
  rdquo: "\u201d",
  mdash: "\u2014",
  ndash: "\u2013",
  hellip: "\u2026",
  bull: "\u2022",
  middot: "\u00b7",
  deg: "\u00b0",
  times: "\u00d7",
  minus: "\u2212",
  laquo: "\u00ab",
  raquo: "\u00bb",
  euro: "\u20ac",
  pound: "\u00a3",
  cent: "\u00a2",
  copy: "\u00a9",
  reg: "\u00ae",
  trade: "\u2122",
})

// One pass, so an escaped entity (&amp;lt;) decodes to the text "&lt;" rather
// than being decoded twice into "<". Unknown names and out-of-range code points
// are left as written.
export function decodeHtmlEntities(text: string): string {
  return text.replace(/&(#[xX][0-9a-fA-F]+|#\d+|[a-zA-Z]+);/g, (match, body: string) => {
    if (body.startsWith("#")) {
      const hex = body[1] === "x" || body[1] === "X"
      const cp = hex ? parseInt(body.slice(2), 16) : parseInt(body.slice(1), 10)
      return numericEntity(cp) || match
    }
    const key = body.toLowerCase()
    return Object.hasOwn(NAMED_ENTITIES, key) ? NAMED_ENTITIES[key] : match
  })
}

/**
 * Characters a reader of the posting never sees but a model reading this
 * output does: C0/C1 controls other than tab, newline and carriage return, the
 * soft hyphen, bidi marks/embeddings/overrides/isolates, zero-width characters
 * and invisible operators, the BOM, variation selectors, and Unicode tag
 * characters (U+E0000-E007F), which can spell out a whole hidden instruction.
 * Listing text is third-party data, and these arrive raw in a portal's JSON or
 * markup as easily as through a numeric entity.
 */
const INVISIBLE_CHARS =
  /[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F-\u009F­؜᠎​-‏‪-‮⁠-⁯︀-️﻿\u{E0000}-\u{E007F}\u{E0100}-\u{E01EF}]/gu

/** Strip INVISIBLE_CHARS from every string in a result, recursively: the CLI's output boundary. */
export function stripInvisible<T>(value: T): T {
  if (typeof value === "string") return value.replace(INVISIBLE_CHARS, "") as T
  if (Array.isArray(value)) return value.map(stripInvisible) as T
  if (value !== null && typeof value === "object" && Object.getPrototypeOf(value) === Object.prototype) {
    return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, stripInvisible(v)])) as T
  }
  return value
}

// Quoted attribute values may hold `>` or a close-tag string; neither ends the tag.
const ATTRS = String.raw`(?:[^>"']|"[^"]*"|'[^']*')*`

const VOID_TAGS = new Set(["area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"])

/** Whether an opening tag's attributes keep it from rendering: `hidden`, or an inline style that hides it. */
function isHiddenTag(attrs: string): boolean {
  for (const m of attrs.matchAll(/([^\s"'=/>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+)))?/g)) {
    const name = m[1].toLowerCase()
    const value = m[2] ?? m[3] ?? m[4] ?? ""
    if (name === "hidden") return true
    if (name === "style" && /(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*hidden|mso-hide\s*:\s*all)\b/i.test(value)) {
      return true
    }
  }
  return false
}

/**
 * Drop markup a browser never renders - comments (including Word's
 * conditional ones), <script>/<style>/<template>/<noscript> blocks (a
 * scripting-enabled browser never shows <noscript>), and elements marked
 * hidden - before tags are stripped. A plain tag strip keeps their text, which
 * hands the model words the posting's reader never saw. CSS-only tricks
 * (off-screen, zero font size) need a renderer and are not caught here.
 */
export function visibleHtml(html: string): string {
  const src = html
    .replace(/<!--[\s\S]*?(?:-->|$)/g, "")
    .replace(/<(script|style|template|noscript)\b[^>]*>[\s\S]*?(?:<\/\1\s*>|$)/gi, "")
  // One pass, collecting what is kept: slicing the string per hidden element
  // would make a page full of them quadratic.
  const open = new RegExp(`<([a-zA-Z][a-zA-Z0-9-]*)(\\s${ATTRS})?>`, "g")
  const kept: string[] = []
  let from = 0
  let m: RegExpExecArray | null
  while ((m = open.exec(src)) !== null) {
    if (!m[2] || !isHiddenTag(m[2])) continue
    const tag = m[1].toLowerCase()
    let end = open.lastIndex
    if (!VOID_TAGS.has(tag)) {
      // Skip to the matching close tag, counting nested same-name elements. An
      // unclosed hidden element runs to the end: failing closed drops visible
      // text, failing open would leak the hidden text.
      // Every tag is matched whole, so a close tag inside a quoted attribute is skipped.
      const same = new RegExp(`<(/?)([a-zA-Z][a-zA-Z0-9-]*)${ATTRS}>`, "g")
      same.lastIndex = end
      end = src.length
      let depth = 1
      let s: RegExpExecArray | null
      while ((s = same.exec(src)) !== null) {
        if (s[2].toLowerCase() !== tag) continue
        if (s[1]) depth--
        else depth++
        if (depth === 0) {
          end = same.lastIndex
          break
        }
      }
    }
    kept.push(src.slice(from, m.index))
    from = end
    open.lastIndex = end
  }
  kept.push(src.slice(from))
  return kept.join("")
}


function stripTags(html: string): string {
  return visibleHtml(html).replace(new RegExp(`<${ATTRS}>`, "g"), " ").replace(/\s+/g, " ").trim()
}

/** Turn an HTML fragment into one line of plain text. */
export function htmlToText(html: string): string {
  return decodeHtmlEntities(stripTags(html))
}

/**
 * Turn the description HTML into readable plain text, keeping paragraph and
 * list structure: block ends become newlines, list items become "- " lines.
 */
export function htmlToParagraphs(html: string): string {
  const marked = visibleHtml(html)
    .replace(/<li\b[^>]*>/gi, "\n- ")
    .replace(/<br\s*\/?>/gi, "\n")
    .replace(/<\/(p|div|ul|ol|li|h[1-6]|blockquote|tr)\s*>/gi, "\n")
  return decodeHtmlEntities(marked.replace(new RegExp(`<${ATTRS}>`, "g"), " "))
    .split("\n")
    .map((line) => line.replace(/[ \t]+/g, " ").trim())
    .join("\n")
    .replace(/\n{3,}/g, "\n\n")
    .replace(/(?<=^- .*)\n\n(?=- )/gm, "\n")
    .trim()
}

/** "<companySlug>/<jobSlug>" from a guid such as https://himalayas.app/companies/acme/jobs/dev-123. */
export function idFromGuid(guid: string): string | null {
  const m = guid.match(/^https:\/\/himalayas\.app\/companies\/([a-z0-9-]+)\/jobs\/([a-z0-9-]+)\/?$/i)
  return m ? `${m[1]}/${m[2]}` : null
}

function isoDate(seconds: number | null | undefined): string | null {
  if (typeof seconds !== "number" || !isFinite(seconds) || seconds <= 0) return null
  return new Date(seconds * 1000).toISOString().slice(0, 10)
}

/** Countries a candidate must live in; an empty list means open worldwide. */
function locationOf(job: HimalayasRawJob): string {
  const countries = job.locationRestrictions ?? []
  if (countries.length === 0) return "Worldwide"
  if (countries.length <= 3) return countries.join(", ")
  // The portal is global, so no country is moved up: the first three as sent, then a count.
  return `${countries.slice(0, 3).join(", ")} +${countries.length - 3}`
}

function salaryOf(job: HimalayasRawJob): string | null {
  const { minSalary: min, maxSalary: max } = job
  if (typeof min !== "number" && typeof max !== "number") return null
  const range = typeof min === "number" && typeof max === "number" && min !== max ? `${min}-${max}` : String(min ?? max)
  return [range, job.currency, job.salaryPeriod].filter(Boolean).join(" ")
}

export function toCard(job: HimalayasRawJob): JobCard {
  return {
    id: idFromGuid(job.guid) ?? job.guid,
    title: (job.title || "").trim(),
    company: job.companyName || null,
    location: locationOf(job),
    date: isoDate(job.pubDate),
    url: job.guid,
    seniority: job.seniority?.length ? job.seniority.join(", ") : null,
    employmentType: job.employmentType || null,
    salary: salaryOf(job),
  }
}

export function toDetail(job: HimalayasRawJob): JobDetail {
  return {
    ...toCard(job),
    description: job.description ? htmlToParagraphs(job.description) || null : null,
    categories: job.categories ?? [],
    applicationDeadline: isoDate(job.expiryDate),
    applyUrl: job.applicationLink || null,
  }
}
