import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { parseJSON, runWithFixture, type FixtureRoute } from "./helpers";

const ID = "devsu/junior-semi-senior-developers-fully-automated-process-8262431768";
const DETAIL: FixtureRoute = {
  origin: "https://himalayas.app",
  pathPrefix: `/jobs/api/companies/${ID.replace("/", "/jobs/")}`,
  fixture: "detail-devsu.json",
  contentType: "application/json",
};

interface Detail {
  id: string;
  title: string;
  description: string | null;
  applyUrl: string | null;
  applicationDeadline: string | null;
}

describe("himalayas-cli detail (saved response)", () => {
  test("accepts a search id and returns readable text", async () => {
    const { result, requests } = await runWithFixture(["detail", ID], DETAIL);
    const job = parseJSON<Detail>(result);
    expect(requests).toHaveLength(1);
    expect(job.id).toBe(ID);
    expect(job.title).toBe("Junior / Semi Senior Developers - Fully Automated Process");
    expect(job.description).toContain("Showcase your skills");
    expect(job.description).not.toMatch(/<[a-z/]/i);
    expect(job.description).toContain("\n");
    expect(job.applicationDeadline).toMatch(/^\d{4}-\d{2}-\d{2}$/);
    expect(job.applyUrl).toStartWith("https://");
  });

  test("accepts the result url and prints plain text", async () => {
    const url = `https://himalayas.app/companies/${ID.replace("/", "/jobs/")}`;
    const { result } = await runWithFixture(["detail", url, "--format", "plain"], DETAIL);
    expect(result.exitCode).toBe(0);
    expect(result.stdout.split("\n")[0]).toBe("Junior / Semi Senior Developers - Fully Automated Process");
    expect(result.stdout).toContain("Apply: https://");
  });

  test("hidden markup and invisible characters never reach the output", async () => {
    const saved = JSON.parse(readFileSync(join(import.meta.dir, "fixtures", DETAIL.fixture), "utf-8"));
    saved.job.title = "Junior​ Dev\u{E0041}eloper";
    saved.job.description =
      "<p>Visible text.</p><!-- comment text --><div style=\"display:none\">hidden div text</div>" +
      "<span hidden>hidden span text</span><script>script text</script><ul><li><p>item one</p></li><li><p>item two</p></li></ul>";
    const { result } = await runWithFixture(["detail", ID], { ...DETAIL, body: JSON.stringify(saved) });
    const job = parseJSON<Detail>(result);
    expect(job.title).toBe("Junior Developer");
    expect(job.description).toBe("Visible text.\n\n- item one\n- item two");
  });
});
