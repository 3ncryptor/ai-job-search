import { describe, expect, test } from "bun:test";
import { runCLI } from "./helpers";

// Every case fails before any request: the default preload throws on fetch.
function expectJsonError(result: { exitCode: number; stderr: string }, code: string) {
  expect(result.exitCode).toBe(1);
  const err = JSON.parse(result.stderr);
  expect(err.error).toBeTruthy();
  expect(err.code).toBe(code);
}

describe("himalayas-cli argument validation", () => {
  test("non-numeric --limit, --page and --jobage exit 1 with BAD_ARG", async () => {
    for (const flag of ["--limit", "--page", "--jobage"]) {
      expectJsonError(await runCLI(["search", "-q", "developer", flag, "abc"]), "BAD_ARG");
    }
  });

  test("bad --sort, --ai-training, --format and a missing value exit 1 with BAD_ARG", async () => {
    expectJsonError(await runCLI(["search", "--sort", "newest"]), "BAD_ARG");
    expectJsonError(await runCLI(["search", "--ai-training", "maybe"]), "BAD_ARG");
    expectJsonError(await runCLI(["search", "--format", "xml"]), "BAD_ARG");
    expectJsonError(await runCLI(["search", "-q"]), "BAD_ARG");
  });

  test("search rejects words after the command instead of ignoring them", async () => {
    expectJsonError(await runCLI(["search", "junior", "developer"]), "BAD_ARG");
    expectJsonError(await runCLI(["search", "-q", "developer", "extra"]), "BAD_ARG");
  });

  test("an unknown flag exits 1 with UNKNOWN_FLAG", async () => {
    expectJsonError(await runCLI(["search", "-q", "developer", "--country", "BR"]), "UNKNOWN_FLAG");
    expectJsonError(await runCLI(["detail", "acme/dev-1", "--limit", "5"]), "UNKNOWN_FLAG");
  });

  test("detail rejects a bad or missing --format and a second identifier", async () => {
    expectJsonError(await runCLI(["detail", "acme/dev-1", "--format", "table"]), "BAD_ARG");
    expectJsonError(await runCLI(["detail", "acme/dev-1", "--format", "xml"]), "BAD_ARG");
    expectJsonError(await runCLI(["detail", "acme/dev-1", "--format"]), "BAD_ARG");
    expectJsonError(await runCLI(["detail", "acme/dev-1", "acme/dev-2"]), "BAD_ARG");
  });

  test("detail without an id exits 1 with NO_ID", async () => {
    expectJsonError(await runCLI(["detail"]), "NO_ID");
  });

  test("detail rejects other hosts, http and malformed ids before fetching", async () => {
    expectJsonError(await runCLI(["detail", "12345"]), "BAD_ID");
    expectJsonError(await runCLI(["detail", "https://example.com/companies/a/jobs/b"]), "BAD_ID");
    expectJsonError(await runCLI(["detail", "http://himalayas.app/companies/a/jobs/b"]), "BAD_ID");
    expectJsonError(await runCLI(["detail", "a/../b"]), "BAD_ID");
  });

  test("an unknown command exits 1 with BAD_CMD", async () => {
    expectJsonError(await runCLI(["apply"]), "BAD_CMD");
  });

  test("a network failure is reported as a JSON error, not a crash", async () => {
    expectJsonError(await runCLI(["search", "-q", "developer"]), "SEARCH_FAILED");
    expectJsonError(await runCLI(["detail", "acme/dev-1"]), "DETAIL_FAILED");
  });
});
