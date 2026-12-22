import { afterEach, describe, expect, test } from "bun:test";
import { JobClosedError, jsonFetch } from "../src/helpers";

// The portal contract requires backoff on 429/5xx. These tests pin the retry
// loop offline: a stubbed fetch counts attempts, and a stubbed setTimeout
// records each requested delay and then fires immediately, so the exhaustion
// case checks the real 500ms -> 8s backoff schedule without sleeping through it.

const URL_SEARCH = "https://himalayas.app/jobs/api/search?q=developer";
const originalFetch = globalThis.fetch;
const originalSetTimeout = globalThis.setTimeout;

afterEach(() => {
  globalThis.fetch = originalFetch;
  globalThis.setTimeout = originalSetTimeout;
});

function instantTimers(): number[] {
  const delays: number[] = [];
  globalThis.setTimeout = ((fn: () => void, ms?: number) => {
    delays.push(ms ?? 0);
    return originalSetTimeout(fn, 0);
  }) as unknown as typeof setTimeout;
  return delays;
}

function stubFetch(responses: Array<() => Response>): { calls: number; userAgents: string[] } {
  const state = { calls: 0, userAgents: [] as string[] };
  globalThis.fetch = (async (_input: unknown, init?: RequestInit) => {
    state.userAgents.push(new Headers(init?.headers).get("User-Agent") ?? "");
    const i = Math.min(state.calls, responses.length - 1);
    state.calls++;
    return responses[i]();
  }) as unknown as typeof fetch;
  return state;
}

describe("jsonFetch redirect handling", () => {
  test("asks fetch not to follow redirects", async () => {
    let redirect: RequestRedirect | undefined;
    globalThis.fetch = (async (_input: unknown, init?: RequestInit) => {
      redirect = init?.redirect;
      return Response.json({ totalCount: 0, jobs: [] });
    }) as unknown as typeof fetch;

    await jsonFetch(URL_SEARCH);
    expect(redirect).toBe("manual");
  });

  test("refuses a 3xx instead of following it off himalayas.app", async () => {
    instantTimers();
    for (const status of [301, 302, 307, 308]) {
      const state = stubFetch([
        () => new Response("", { status, headers: { Location: "https://example.com/jobs" } }),
      ]);
      await expect(jsonFetch(URL_SEARCH)).rejects.toThrow(/redirected/);
      expect(state.calls).toBe(1);
    }
  });
});

describe("jsonFetch retry/backoff", () => {
  test("retries a 429 and succeeds on the next attempt", async () => {
    instantTimers();
    const state = stubFetch([
      () => new Response("", { status: 429 }),
      () => Response.json({ totalCount: 0, jobs: [] }),
    ]);

    const data = await jsonFetch<{ jobs: unknown[] }>(URL_SEARCH);
    expect(data?.jobs).toEqual([]);
    expect(state.calls).toBe(2);
  });

  test("waits the Retry-After seconds a 429 asks for, capped at 60s", async () => {
    const delays = instantTimers();
    stubFetch([
      () => new Response("", { status: 429, headers: { "Retry-After": "7" } }),
      () => new Response("", { status: 429, headers: { "Retry-After": "600" } }),
      () => Response.json({ totalCount: 0, jobs: [] }),
    ]);

    await jsonFetch(URL_SEARCH);
    expect(delays).toEqual([7000, 60000]);
  });

  test("returns null on 404 without retrying", async () => {
    const state = stubFetch([() => new Response("", { status: 404 })]);

    expect(await jsonFetch(URL_SEARCH)).toBeNull();
    expect(state.calls).toBe(1);
  });

  test("reports a closed job on 410 without retrying", async () => {
    const state = stubFetch([() => new Response("", { status: 410 })]);

    await expect(jsonFetch(URL_SEARCH)).rejects.toBeInstanceOf(JobClosedError);
    expect(state.calls).toBe(1);
  });

  test("gives up after the initial attempt plus six retries on persistent 5xx, backing off exponentially", async () => {
    const delays = instantTimers();
    const state = stubFetch([() => new Response("", { status: 503 })]);

    await expect(jsonFetch(URL_SEARCH)).rejects.toThrow(/503/);
    expect(state.calls).toBe(7);
    // 500ms doubling to an 8s cap, each plus up to 500ms of jitter.
    const base = [500, 1000, 2000, 4000, 8000, 8000];
    expect(delays).toHaveLength(base.length);
    delays.forEach((ms, i) => {
      expect(ms).toBeGreaterThanOrEqual(base[i]);
      expect(ms).toBeLessThan(base[i] + 500);
    });
  });

  test("identifies itself with the tool's own User-Agent", async () => {
    const state = stubFetch([() => Response.json({ totalCount: 0, jobs: [] })]);

    await jsonFetch(URL_SEARCH);
    expect(state.userAgents[0]).toBe("Mozilla/5.0 (compatible; himalayas-cli/1.0)");
  });
});
