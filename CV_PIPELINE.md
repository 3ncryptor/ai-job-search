# How a CV gets built

Finding the right job is half the work; the other half is a CV that makes the
reader stop. This page walks through what happens between **Build CV** on a
lead and the one-page PDF, in plain words. [PERSONA_CV.md](PERSONA_CV.md) has
every setting and command.

```
persona.json ──┐
 (your facts)  │    1 read the job   2 pick 3 projects   3 choose bullets
               ├──▶ ───────────────▶ ─────────────────▶ ───────────────┐
seen_jobs.json ┘                                                      │
 (the lead)                                                           ▼
                  6 check the layout ◀── 5 check every claim ◀── 4 reword (Claude, optional)
                          │
                          ▼
              cv/persona/<company>_<role>/cv.pdf, cv.html, cv.json
```

## What goes in

- **Your persona** (`persona.json`): the facts a CV may use and nothing else.
  Name, contact links, summary, education, experience, skills,
  extra-curriculars, and your projects.
- **Your projects come only from your public GitHub.** `persona.py github`
  reads every public repository: its description, language, topics, stars,
  live link, and what its README says the project does (its opening sentence
  and feature bullets). Your own `highlights` for a project come before the
  README's lines. Anything you hide never appears.
- **The lead**: the job's title, company and the skills read from the posting.
- **Your project memory** (`project_memory.json`, gitignored): every project
  reviewed once, with a tier from P0 (leads a CV) to P3 (left off). See below.

## 0. Review each project once (the project memory)

Reading every repository for every job would be slow and costly, so each one
is reviewed once and the review is kept until you push to it again:

```bash
python3 tools/project_memory.py scan      # free: git facts and a first tier
python3 tools/project_memory.py review    # Claude reads each project once
python3 tools/project_memory.py tier DeskBuddy skip   # your call, kept
```

- **Facts, free.** `scan` clones each shown project (your public GitHub only,
  nothing run) and reads what git shows: when it started and was last pushed,
  how many commits are yours, files and languages, tests, CI, release tags and
  a build plan. Those give a first tier.
- **Claude's review, once.** `review` gives Claude Code the README, the build
  plan, the file list, the manifest and the biggest source files, with no
  tools. It answers what the project does, how hard the problem is, the
  quality of the work, whose it is, the roles it fits, a tier with its
  reasons, and up to six CV bullets. Every bullet goes through the same claim
  check as a CV's rewrites against that material, so a review can't invent a
  number or a tool. It runs with your tailoring settings.
- **Your call wins.** Pin any project to P0 to P3, or "skip" to keep it off
  every CV, in the dashboard's **Projects** view (key `9`) or with `tier`.
  `auto` goes back to the review.
- **Refreshed only on change.** Each review is tied to the repository's last
  commit. A push means a new scan and a new review; an untouched repository is
  never read again.

## 1. Read the job

The title and skills say what kind of role it is: AI, backend, full-stack,
data, DevOps, security or general. That chooses the summary and nudges which
projects count.

## 2. Pick three projects for this job

With a project memory, the search goes tier by tier: it takes the P0 projects
that fit this job first, then P1 only if P0 has fewer than three that fit,
and so on. A project "fits" when the part of its score about this job (its
skills, the role's words, the posting's words) reaches 2, about one required
skill. If fewer than three fit anywhere, the gap is filled from the best tiers.
A repository not reviewed yet counts as P2.

Within a tier, every project is scored against this posting:

| What the project shows | Points |
|---|---|
| A skill the posting requires | 2 |
| A nice-to-have skill | 1 |
| A word that names this kind of role ("agent", "api", "web") | 0.5 each, up to 4 |
| One of the posting's own words | 0.3 each, up to 6 |
| A line you or its README wrote | 0.6 (yours) or 0.4 (README) each, up to 4 |
| A live link, or 10 stars or more | 0.5 each |

The best project goes first. Then a skill it already shows counts only a
quarter for the next pick, so the three projects cover more of the job
between them instead of repeating it. A project needs at least `min_bullets`
lines to be picked. `persona_cv.py plan --job <key>` prints each pick's score
and why ("shows python, llm, rag; ai work (agent, llm); live link").

## 3. Choose the bullets

Every project gets the same number of bullets: as many as all three have, up
to `max_bullets` (4), never fewer than `min_bullets` (3) unless a project has
no more. The lines that name the job's skills come first.

## 4. Reword for the job (with Claude)

With Claude tailoring on, Claude Code rewrites the summary and the project
bullets for this job. It gets the job's title and skills, and everything you
and your READMEs say about each picked project, and nothing else: no
contact details, no tools. It's asked for exactly the same number of bullets
per project, each one sentence that fills one printed line, in a plain voice
that states facts about your own work.

## 5. Check every claim

Each rewritten line is checked against what you wrote for that project. It's
refused, and your own line kept, if it adds a number, a skill or a name you
never wrote, uses a word that isn't in your lines (beyond plain glue words and
verbs like built or improved), or uses an em dash. So "used by Google" or
"five million users" can never get in. The whole CV is checked once more
before it's written.

## 6. Check the layout

The PDF is built with Typst, and the template measures itself: how much of
its line each bullet fills, and how many pages the CV takes. The rules:

- **One page.** With four bullets each it may not fit; then every project
  drops to three.
- **Every bullet on one line,** and each project bullet filling at least
  `line_fill` (85%) of it, so no bullet ends with half a line empty.
- **The same number of bullets** for every project.

A project bullet that wraps or runs short goes back to Claude once, with its
measurement ("fills 72% of the line"), and the new line goes through the same
claim check. If the CV still breaks a rule, it's written so you can see it,
but the problems are listed in `cv.json`, the build exits with an error, the
dashboard says what's wrong, and **Apply** refuses it until it's rebuilt.

## What comes out

`cv/persona/<company>_<role>/`: `cv.pdf` to send, `cv.html` to read anywhere,
and `cv.json`, the record of why each project was picked, which job skills
the CV covers and misses, every rewrite that was refused, and the measured
layout.

## Making it better

- **Set your tiers.** A minute in the Projects view beats any score: pin your
  best work to P0 and skip what you'd never show.
- **Write highlights for your best projects.** Your own lines always come
  first, then the review's checked bullets, then README lines.
- **Keep READMEs honest and specific.** A README's feature bullets can
  appear on a CV, so they're worth writing as you'd want a reader to see them.
- **Hide what you'd never show** (`"hide": true`), such as coursework or a
  joke repository.
