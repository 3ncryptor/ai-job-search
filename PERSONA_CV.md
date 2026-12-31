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
| `projects[].highlights` | Up to a few one-line bullets per project |
| `projects[].hide` | Leave a project out of every CV |
| `rules.projects_per_cv` | How many projects a CV shows (default 3) |
| `rules.page_limit` | The page count a CV must fit (default 1) |

**Projects come from your public GitHub only.** `persona.py github` reads your
public repositories and merges them in; archived ones are left out and a fork
comes in hidden, because most forks hold someone else's work (unhide one you
built on). A refresh updates what GitHub owns (description, language, topics,
stars, last push) and keeps what you wrote. A repository that disappears is
hidden, never deleted. A project that isn't one of your public repositories,
such as client or private work, is refused unless you set
`rules.hand_added_projects` to `true`.

If `api.github.com` is out of reach (a proxy, a rate limit), save the list
another way and pass it in: `gh api users/<name>/repos --paginate > repos.json`,
then `persona.py github --user <name> --repos-json repos.json --write`.

## A CV for one job

```bash
python3 tools/persona_cv.py plan  --job <key>          # what it would pick, and why
python3 tools/persona_cv.py build --job <key> [--claude]
```

Or press **Build CV** on a lead in the dashboard. The CV:

1. **Reads the kind of role** from the title and the job's skills.
2. **Picks your projects** that cover the job's skills best (required skills
   count twice; skills the model read from the posting beat keyword matches).
   A project you wrote highlights for counts for more than one required
   skill, so a described project beats a one-line blurb.
3. **Moves lines up** that name the job's skills, in projects, experience and
   skill groups. Your order stays wherever nothing matches.
4. **Uses your summary** for that kind of role.
5. With `--claude` (or `tailoring.enabled` in `pipeline_settings.json`),
   **Claude Code rewords** the summary and bullets with no tools, from the CV's
   own lines and the job's title and skills. Your contact details are never in
   the prompt.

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
| `cv.json` | The CV, the kind of role, the job skills it covers and misses, and the tailoring record |
| `cv.html` | Opens in any browser and prints to one A4 page. No scripts, no outside requests |
| `cv.typ`, `cv.pdf` | When [Typst](https://typst.app) is installed (`brew install typst`, or `pip install typst`), from `templates/cv/persona-one-page/` |

The build reports the PDF's page count, and says when it is over
`rules.page_limit`. The Typst template reads the CV from `cv.json`, so nothing
in a posting or your persona is ever read as Typst code.

## Apply

Once you've read the CV, **Apply** on the lead in the dashboard (or
`python3 tools/applications.py prepare --job <key>`) records the lead in
`job_search_tracker.csv` as `drafted`, the same row `/apply` writes, with the
CV, the fit score and the posting's link, then opens the posting. **You submit
it there yourself**; nothing is sent from here. Then **I've submitted it**
(`applications.py applied --job <key>`) moves the row to `applied` with
today's date, as `/outcome` does.

A lead your filters failed is refused, a lead they held for review asks you to
confirm, and a lead with no CV built yet is refused.
