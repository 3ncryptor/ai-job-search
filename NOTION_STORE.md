# Notion as the store

`tools/notion_store.py` keeps a Notion database in step with `job_scraper/seen_jobs.json`:
one row per posting your filters didn't fail, with its pay, fit score, matched and missing
skills, and your filters' verdict. It runs without a chat, so the scheduled pipeline
(`PIPELINE.md`) can call it after each run.

It differs from `/notion-sync` in two ways. `/notion-sync` runs inside Claude Code through
the Notion MCP server and only ever writes; this tool uses the Notion REST API with an
integration token and also reads one column back: **Decision**. The two write separate
databases, so you can use both.

## Set it up

1. Create an internal integration at https://www.notion.so/my-integrations and copy its
   token.
2. Put the token in the repo's `.env` (gitignored), or export it in the environment the
   pipeline runs in:

   ```bash
   NOTION_TOKEN=ntn_...
   ```

   The token is read from there only. It is never written to a file, a log or the run's
   report, and nothing sends it anywhere but `api.notion.com`: the tool follows no
   redirects. A value that isn't shaped like a token (letters, digits, `_` and `-`) is
   refused without being shown.
3. In Notion, pick or make the page the database should live under, and share it with the
   integration (the page's `...` menu > Connections).
4. Create the database:

   ```bash
   python3 tools/notion_store.py setup --parent "<the page's link>"
   ```

   This makes a database called "Job Search Pipeline" under that page and remembers it in
   `job_scraper/notion_store.json` (gitignored). It refuses to make a second one; to start
   over, delete that file.
5. Sync:

   ```bash
   python3 tools/notion_store.py sync              # pull decisions, push new and changed jobs
   python3 tools/notion_store.py sync --include-failed
   python3 tools/notion_store.py status            # the database and the last sync
   ```

   To sync after every scheduled run, set `"notion": {"enabled": true}` in
   `pipeline_settings.json`.

## What syncs

| Direction | What |
|-----------|------|
| Repo to Notion | Every posting in `seen_jobs.json` whose filter verdict isn't `fail` (all of them with `--include-failed`). A row is updated only when the posting changed since the last sync, and a posting that already has a row keeps it current even after it fails your filters, so its verdict shows |
| Notion to repo | The **Decision** column, when you set it to `shortlist` or `skip`, or clear it, in Notion. It lands in the posting's `user_decision`, the field the dashboard's buttons write. If you changed a decision in both places since the last sync, the one in Notion wins |

Rows are matched on the **Key** column, so don't edit it: a Key copied onto another row lets
that row set the posting's decision. Rows without a Key, such as notes you add by hand, are
left alone. A row Notion refuses is counted under `failed` in the sync's report and tried
again next time; the others still sync. If Notion stops answering or refuses the token
partway, the sync stops there and keeps what it had already done. A row you delete in Notion comes back on the next sync;
set Decision to `skip` to put one aside instead. Columns the tool needs and an older
database lacks are added on the next sync; columns you add yourself are left alone.

A sync takes the pipeline's lock (`job_scraper/pipeline.lock`), so it never runs at the
same time as a scheduled run that writes the same file. Notion allows about three requests
a second; the tool paces its writes and retries when Notion asks it to slow down.
