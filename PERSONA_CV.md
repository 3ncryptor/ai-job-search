# Persona and tailored one-page CVs

`/apply` drafts a CV and a cover letter with a drafter and a reviewer agent.
This is the quick path next to it: a one-page CV for any lead, built in a
second from facts you wrote once, and reworded by Claude only where every
change can be checked against those facts.

## Your persona (`persona.json`)

```bash
python3 tools/persona.py init                          # copies persona.example.json
python3 tools/persona.py github --user <github name> --write
python3 tools/persona.py check
```

`persona.json` is gitignored. It holds your name, contact links, a summary,
education, experience, skill groups, activities and projects, all in your own
words. Optional fields:

| Field | What it does |
|---|---|
| `summaries` | A summary per kind of role (`ai`, `backend`, `fullstack`, `data`, `devops`, `security`), used instead of `summary` for that kind |
| `projects[].summary` | Your one-line description of a project, shown instead of GitHub's |
| `projects[].highlights` | One-line bullets per project, in your words; used before its README's |
| `projects[].hide` | Leave a project out of every CV |
| `rules.projects_per_cv` | How many projects a CV shows (default 3) |
| `rules.min_bullets`, `rules.max_bullets` | Bullets per project, the same for every project on a CV (default 3 to 4) |
| `rules.line_fill` | How much of its line each project bullet must fill (default 0.85) |
| `rules.page_limit` | The page count a CV must fit (default 1) |

**Projects come from your public GitHub only.** `persona.py github` reads your
public repositories and merges them in; archived ones are left out and a fork
comes in hidden, because most forks hold someone else's work (unhide one you
built on). A refresh updates what GitHub owns (description, language, topics,
stars, last push, and its README facts) and keeps what you wrote. Each
README's opening sentence and feature bullets become `projects[].readme`, so a
project you haven't written highlights for still has real lines to show; setup
steps, reference and caveats are left out, and a README with a Team or Authors
heading marks the project as team work (the CV says so). Copy the README lines
you like into `highlights` and tidy them: yours always come first. Your
profile repository comes in hidden. A repository that disappears is
hidden, never deleted. A project that isn't one of your public repositories,
such as client or private work, is refused unless you set
`rules.hand_added_projects` to `true`.

If `api.github.com` is out of reach (a proxy, a rate limit), save the list
another way and pass it in: `gh api users/<name>/repos --paginate > repos.json`,
then `persona.py github --user <name> --repos-json repos.json --write`. Add
`--readmes DIR` with one `<repository name>.md` per repository, or
`--no-readmes` to keep the README facts you have. Reading every README costs
one request per repository, so with many repositories set `GITHUB_TOKEN`; a
rate limit stops the reads and keeps what the last refresh found.

## Your project memory

`tools/project_memory.py` reviews each shown project once (git facts for free,
then Claude's review) and keeps it in `project_memory.json` (gitignored),
keyed to the repository's last commit. Each project gets a tier, P0 to P3; you
can pin any tier, or skip a project, in the dashboard's Projects view or with
`project_memory.py tier NAME P1`. [CV_PIPELINE.md](CV_PIPELINE.md) explains it.

## A CV for one job

```bash
python3 tools/persona_cv.py plan  --job <key>          # what it would pick, and why
python3 tools/persona_cv.py build --job <key> [--claude]
```

Or press **Build CV** on a lead in the dashboard. The CV:

1. **Reads the kind of role** from the title and the job's skills.
2. **Picks three projects for this job.** With a project memory it looks
   among your P0 projects first and moves to the next tier only when too few
   fit. Within a tier, every project you haven't hidden is scored against the
   posting: its required skills count twice, its
   nice-to-have skills once, words that name the kind of role ("agent" for an
   AI role, "api" for backend) and the posting's own words a little, and a live
   link or ten stars a little more. A skill another pick already shows counts
   only a quarter, so the three cover more of the job between them. A project
   needs `min_bullets` lines to be picked. `plan` prints each pick's score and
   why.
3. **Gives every project the same number of bullets**: as many as all three
   have, up to `max_bullets`, and `min_bullets` when more won't fit the page.
   Lines that name the job's skills come first.
4. **Moves lines up** that name the job's skills in experience and skill
   groups. Your order stays wherever nothing matches.
5. **Uses your summary** for that kind of role.
6. With `--claude` (or `tailoring.enabled` in `pipeline_settings.json`),
   **Claude Code rewrites** the summary and the project bullets for the job,
   with no tools, from everything you and your READMEs say about each project
   and the job's title and skills: the same number of bullets for every
   project, each one sentence that fills one printed line. Your contact
   details are never in the prompt.
7. **Measures the layout** when Typst is installed. The template records how
   much of its line each bullet fills and how many pages the CV takes, and the
   build reads that back. A CV over `page_limit` drops to `min_bullets`; a
   project bullet that wraps or fills less than `line_fill` of its line goes
   back to Claude once with its measurement. A CV that still misses is written
   with the problems in `cv.json` under `layout`, `build` exits with 2, the
   dashboard says what's wrong, and Apply refuses it until you rebuild.
   Without Typst only the bullet counts can be checked.

The sections come in one order for every role: summary, education, work
experience, personal projects, skills, extra-curricular activities.

Every reworded line is checked before it is used. A line is refused, and yours
kept, if it states a number, a skill or a name that isn't in what you wrote
for that project or entry (or, for a skill, in your skills list), uses any
word you never wrote there (beyond sentence glue and a short list of plain
verbs such as built or improved, so "five million users" or "used by google"
can't slip in), uses an em dash, or is longer than 240 characters. Your own
lines, unchanged, always pass. The refusals are listed in `cv.json`
under `tailoring.rejected`. A finished CV is checked once more as a whole; one
that fails is never written.

## What you get

`cv/persona/<company>_<role>/` (gitignored):

| File | |
|---|---|
| `cv.json` | The CV, the kind of role, why each project was picked, the job skills it covers and misses, the tailoring record and the measured layout |
| `cv.html` | Opens in any browser and prints to one A4 page. No scripts, no outside requests |
| `cv.typ`, `cv.pdf` | When [Typst](https://typst.app) is installed (`brew install typst`, or `pip install typst`), from `templates/cv/persona-one-page/` |

The build reports the page count and the measured layout. The Typst template
reads the CV from `cv.json`, so nothing in a posting or your persona is ever
read as Typst code.

## Apply

Once you've read the CV, **Apply** on the lead in the dashboard (or
`python3 tools/applications.py prepare --job <key>`) records the lead in
`job_search_tracker.csv` as `drafted`, the same row `/apply` writes, with the
CV, the fit score and the posting's link, then opens the posting. **You submit
it there yourself**; nothing is sent from here. Then **I've submitted it**
(`applications.py applied --job <key>`) moves the row to `applied` with
today's date, as `/outcome` does.

A lead your filters failed is refused, a lead they held for review asks you to
confirm, and a lead with no CV built yet, or with a CV whose measured layout
broke the rules, is refused.
