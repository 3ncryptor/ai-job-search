# Himalayas fixtures

Both files were captured on 2026-12-07 with the CLI's User-Agent
(`Mozilla/5.0 (compatible; himalayas-cli/1.0)`), one request each.

## `search-junior-developer-br.json`

Response of `GET https://himalayas.app/jobs/api/search?q=junior+developer&country=BR&seniority=Entry-level`.
Full response SHA-256: `3ce0941736a4db06cfb52d2d863484fbbc139fd4cc8bc26cf3be40efe6d64d44`.

Only the first three objects of `jobs` are kept, unchanged, together with the
original top-level fields; the JSON is re-serialized with two-space indentation.

## `detail-devsu.json`

Response of `GET https://himalayas.app/jobs/api/companies/devsu/jobs/junior-semi-senior-developers-fully-automated-process-8262431768`,
the first search result above. Full response SHA-256:
`6d427f0aca8f22384faccbcd233d770d2f116a24e8259e8c2394c69e467bbc47`. Kept whole,
re-serialized with two-space indentation.

Neither file holds keys, tokens or personal data: both are public job postings.

## How the tests use them

The CLI tests run the real CLI in a child process. A preload redirects only the
expected Himalayas endpoint to a loopback server that returns the saved file (or a
modified copy given inline); any other request throws. `tests/no-network.ts` blocks
`fetch` entirely for the argument validation tests. No test contacts Himalayas, and
no test regenerates a fixture.
