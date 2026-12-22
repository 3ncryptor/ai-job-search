import { describe, expect, test } from "bun:test";
import { parseJSON, runWithFixture, type FixtureRoute } from "./helpers";

interface JobCard {
  id: string;
  title: string;
  company: string | null;
  location: string | null;
  date: string | null;
  url: string;
  seniority: string | null;
  employmentType: string | null;
  salary: string | null;
}

interface SearchResult {
  meta: { count: number; page: number; totalCount: number | null };
  results: JobCard[];
}

const SEARCH: FixtureRoute = {
  origin: "https://himalayas.app",
  pathPrefix: "/jobs/api/search",
  fixture: "search-junior-developer-br.json",
  contentType: "application/json",
};

describe("himalayas-cli search (saved response)", () => {
  test("maps the saved API response to cards", async () => {
    const { result, requests } = await runWithFixture(["search", "-q", "junior developer", "-l", "BR"], SEARCH);
    const data = parseJSON<SearchResult>(result);
    expect(requests).toHaveLength(1);
    expect(data.meta).toEqual({ count: 3, page: 1, totalCount: 38 });
    expect(data.results.map((j) => j.id)).toEqual([
      "devsu/junior-semi-senior-developers-fully-automated-process-8262431768",
      "sezzle/junior-software-engineer-with-accounting-experience-latam-4135151397",
      "concurrences/junior-ai-full-stack-developer",
    ]);
    expect(data.results[1]).toMatchObject({
      title: "Junior Software Engineer with Accounting Experience (LATAM)",
      company: "Sezzle",
      employmentType: expect.any(String),
      salary: expect.stringContaining("1500"),
    });
    expect(data.results[2].location).toBe("Brazil");
    // A long list keeps the API's order: first three countries, then a count. No country is moved up.
    expect(data.results[0].location).toBe("Anguilla, Antigua and Barbuda, Argentina +42");
    for (const job of data.results) {
      expect(job.url).toStartWith("https://himalayas.app/companies/");
      expect(job.date).toMatch(/^\d{4}-\d{2}-\d{2}$/);
    }
  });

  test("sends query, country, filters, sort and page as API parameters", async () => {
    const { result, requests } = await runWithFixture(
      [
        "search", "-q", "junior developer", "-l", "BR", "--seniority", "Entry-level", "--type", "Intern",
        "--sort", "recent", "--exclude-worldwide", "--page", "3",
      ],
      SEARCH,
    );
    expect(result.exitCode).toBe(0);
    const params = requests[0].searchParams;
    expect(params.get("q")).toBe("junior developer");
    expect(params.get("country")).toBe("BR");
    expect(params.get("seniority")).toBe("Entry-level");
    expect(params.get("employment_type")).toBe("Intern");
    expect(params.get("sort")).toBe("recent");
    expect(params.get("exclude_worldwide")).toBe("true");
    expect(params.get("ai_training")).toBe("hide");
    expect(params.get("page")).toBe("3");
  });

  test("--ai-training show drops the default hide filter", async () => {
    const { requests } = await runWithFixture(["search", "-q", "developer", "--ai-training", "show"], SEARCH);
    expect(requests[0].searchParams.has("ai_training")).toBe(false);
  });

  test("--limit trims the results client-side", async () => {
    const { result } = await runWithFixture(["search", "-q", "junior developer", "--limit", "1"], SEARCH);
    const data = parseJSON<SearchResult>(result);
    expect(data.results).toHaveLength(1);
    expect(data.meta.count).toBe(1);
  });

  test("table and plain formats render the saved cards", async () => {
    const table = await runWithFixture(["search", "-q", "junior developer", "--format", "table"], SEARCH);
    expect(table.result.exitCode).toBe(0);
    expect(table.result.stdout).toContain("concurrences/junior-ai-full-stack-developer");
    const plain = await runWithFixture(["search", "-q", "junior developer", "--format", "plain"], SEARCH);
    expect(plain.result.exitCode).toBe(0);
    expect(plain.result.stdout).toContain("id: sezzle/junior-software-engineer-with-accounting-experience-latam-4135151397");
  });

  test("a response without a job list fails loudly", async () => {
    const { result } = await runWithFixture(["search", "-q", "x"], { ...SEARCH, body: JSON.stringify({ comments: "moved" }) });
    expect(result.exitCode).toBe(1);
    expect(JSON.parse(result.stderr).code).toBe("SEARCH_FAILED");
  });
});
