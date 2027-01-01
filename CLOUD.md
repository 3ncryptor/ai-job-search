# Running it in the background

The search, the CV builds and the outreach drafts all need Claude Code, so they run on a
**worker**: a small loop (`tools/worker.py`) that checks your Notion database every 15 minutes
for rows whose Request column is `queued`, does the work, writes the result back, and runs the
full search once a day. Notion is the queue, so the dashboard (on your laptop or on Vercel) and
the worker never talk to each other directly.

`make deploy` asks where the worker should run and prints the steps that are yours to take.

| Mode | How it runs | Memory | Your steps |
| --- | --- | --- | --- |
| laptop | `make up` / `make down`, or `make up ALWAYS=1` for a LaunchAgent that starts at login | about 28 MB idle; restarts itself past `max_memory_mb` (macOS can't cap a LaunchAgent) | none beyond `make setup` |
| GitHub Actions | `.github/workflows/worker.yml`, once a day and on demand | a fresh runner per run, gone after | a **private** copy of the repo, then 9 secrets, `CLAUDE_CODE_OAUTH_TOKEN` from `claude setup-token` among them |
| VPS | a systemd unit with `MemoryMax` and `CPUQuota=50%` | about 28 MB idle, hard cap at `max_memory_mb` | a small Linux box, `make setup`, then the unit `make deploy` prints |
| Claude cloud | a Claude Code cloud environment on a schedule, set up by `deploy/claude-cloud-setup.sh` | the session's own, gone after | the environment's secrets and a scheduled task |

`make now` (or `make instant`) runs one check straight away instead of waiting; `make now SEARCH=1`
runs the search too. `make up INTERVAL=30` changes how often it checks; the dashboard's
Background worker settings hold the same numbers.

The worker refuses to run in GitHub Actions on a public repository, because Actions logs and
files on a public repository are public. This fork is public, so make a private copy first.

## The hosted dashboard

`make deploy MODE=vercel` prints the steps and `make vercel` deploys `vercel/`. The hosted page
asks for `DASHBOARD_PASSWORD`, keeps you signed in for 12 hours with an HttpOnly cookie signed by
`SESSION_SECRET`, and reads and writes only Notion: Shortlist and Skip set the row's Decision,
and Build CV, Draft cold email and Ask for a referral queue the work for your worker. Settings
pages stay on your laptop's dashboard. `tools/vercel_build.py` copies code only, and refuses to
build if a persona, settings or tracker file ever lands in `vercel/`.

Nothing here sends an email or applies anywhere: drafts stay drafts until you send them yourself.
