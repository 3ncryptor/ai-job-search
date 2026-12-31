# Fit score

`tools/fit_score.py` scores how well a posting's skills match yours, from 0 to 100. It is
a skills match only: it says nothing about how likely a reply is.

## Set up your skills

```bash
python3 tools/fit_score.py init
```

This copies `fit_profile.example.json` to `fit_profile.json`, which is gitignored. List
your skills, each with a level, here or on the dashboard's **Skills** page
(`DASHBOARD.md`), which checks them, saves the file and scores your stored leads again:

```json
{
  "skills": [
    {"name": "Python", "level": "strong"},
    {"name": "PyTorch", "level": "working"},
    {"name": "Airflow", "level": "learning"},
    {"name": "Kedro", "level": "working", "aliases": ["kedro pipelines"]}
  ]
}
```

| Level | Counts a match as |
|-------|-------------------|
| `strong` | 1.0 |
| `working` (the default) | 0.75 |
| `learning` | 0.4 |

Those three values, and how much a required skill weighs against a nice-to-have one (2 to 1
by default), are the profile's `weights`, which you can change:
`"weights": {"strong": 1.0, "working": 0.75, "learning": 0.4, "required": 2.0, "nice_to_have": 1.0}`.

A built-in table folds the usual spellings of about 60 common skills into one name, so
"PyTorch" and "torch" are one skill, as are "k8s" and "Kubernetes". A skill the table
doesn't know is matched by its own name and the `aliases` you give it. Names that are also
ordinary English words count only with their capital letter: "Go", "React", "Swift",
"Excel" and "ML".

## How a score is built

Each score records its basis in `fit_basis`:

| Basis | Where the skills come from | Weighting |
|-------|----------------------------|-----------|
| `keywords` | Every known skill the title and description mention | All alike |
| `jd` | The posting read for its required and nice-to-have skills | Required count twice as much as nice-to-have |

The score is the share of those skills you have, each counted by your level. A posting
that names no skills, or a profile with none, gives `fit_score: null` rather than 0.

When `fit_profile.json` exists, `/scrape`'s store step (`tools/scrape_state.py store`) adds
a `keywords` score to every new entry, while it still has the description:

| Field | Meaning |
|-------|---------|
| `fit_score` | 0 to 100, or `null` |
| `fit_matched` | Skills from the posting you have |
| `fit_missing` | Skills from the posting you don't list |
| `fit_basis` | `keywords` or `jd` |
| `fit_skills_found` / `jd_skills` | The skills the score was built from, kept so it can be rebuilt |

The `jd` reading comes from a model asked to list the posting's required and nice-to-have
skills (`reading_prompt` builds the request from the gated posting text and `parse_reading`
checks the answer). It is separate from `/rank`'s full evaluation, which still decides the
ranking: the fit score is a cheap first pass over every new posting.

## Commands

```bash
python3 tools/fit_score.py check --text posting.txt --title "ML Intern"   # score one posting
python3 tools/fit_score.py rescore                                       # after editing your skills: what would change
python3 tools/fit_score.py rescore --write                               # and save it
```

`rescore` applies new levels and skills from the built-in table to stored entries. A skill
the table doesn't know, or a new alias, is only found in postings stored after you add it,
because the stored entry keeps the skills found, not the posting. One you remove is dropped
from stored entries. A broken `fit_profile.json` never costs a scrape its jobs: `store` warns
and saves them without fit scores.

## Reply odds

The score is a skills match, not a prediction. Once you've logged how your
applications went (`/outcome`, `/gmail-sync`, or **I've submitted it** and a
later status), `python3 tools/reply_odds.py` turns your own history into one:
for each fit band, the share of submitted applications that got an interview
or further. Rejections, no response, and applied rows quiet for 30 days count
as no reply; drafted, withdrawn and recent rows are left out.

A band's estimate is pulled toward your overall rate until it has data of its
own, so one application never shows 0% or 100%, and below five applications
in all it says there isn't enough yet. The dashboard shows it on each lead as
**Reply odds**.

