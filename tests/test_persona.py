"""The persona: the facts a tailored CV may use, with projects from public GitHub only."""

import contextlib
import io
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import persona  # noqa: E402

PERSONA = {
    "name": "Asha Rao",
    "summary": "Backend developer who builds LLM tools in Python.",
    "contact": {"email": "asha@example.com", "links": [{"label": "github.com/asha", "url": "https://github.com/asha"}]},
    "education": [{"school": "Example University", "degree": "B.Tech CS", "dates": "2024 - 2028"}],
    "experience": [{"org": "Acme", "title": "Intern", "dates": "2026", "highlights": ["Built an API in FastAPI."]}],
    "skills": [{"group": "Languages", "items": ["Python", "TypeScript"]}],
    "projects": [{"name": "ragkit", "url": "https://github.com/asha/ragkit", "language": "Python",
                  "highlights": ["Retrieval over 10k documents with hybrid search."]}],
    "rules": {"github_user": "asha"},
}


def repo(name, **extra):
    return {"name": name, "html_url": f"https://github.com/asha/{name}", "owner": {"login": "asha"},
            "description": f"{name} description", "language": "Python", "topics": ["llm"],
            "stargazers_count": 3, "pushed_at": "2026-12-01T00:00:00Z", "homepage": "", **extra}


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def opener_for(pages, calls=None, readmes=None):
    """Serves pages of the repository listing, and README files from `readmes` (name -> markdown);
    a README not there answers 404, as GitHub does for a repository without one."""
    def open_(request, timeout):
        if calls is not None:
            calls.append(request)
        if request.full_url.endswith("/readme"):
            name = request.full_url.rsplit("/", 2)[1]
            if name not in (readmes or {}):
                raise urllib.error.HTTPError(request.full_url, 404, "x", {}, None)
            return FakeResponse(readmes[name].encode())
        page = int(request.full_url.rsplit("page=", 1)[1])
        return FakeResponse(json.dumps(pages[page - 1] if page <= len(pages) else []).encode())
    return open_


class ValidateTests(unittest.TestCase):
    def test_example_is_well_formed(self):
        doc = json.loads((ROOT / "persona.example.json").read_text(encoding="utf-8"))
        _, errors = persona.validate(doc)
        self.assertEqual(errors, [])

    def test_a_good_persona_passes_with_defaults(self):
        checked, errors = persona.validate(json.loads(json.dumps(PERSONA)))
        self.assertEqual(errors, [])
        self.assertEqual(checked["rules"]["projects_per_cv"], 3)
        self.assertFalse(checked["projects"][0]["hide"])

    def test_a_hand_added_project_is_refused_unless_allowed(self):
        doc = json.loads(json.dumps(PERSONA))
        doc["projects"].append({"name": "Client portal", "source": "hand_added", "highlights": ["Built it."]})
        _, errors = persona.validate(doc)
        self.assertTrue(any("only your public GitHub projects" in e for e in errors))
        doc["rules"]["hand_added_projects"] = True
        _, errors = persona.validate(doc)
        self.assertEqual(errors, [])

    def test_a_project_of_someone_elses_repo_is_refused(self):
        doc = json.loads(json.dumps(PERSONA))
        doc["projects"][0]["url"] = "https://github.com/someone/ragkit"
        _, errors = persona.validate(doc)
        self.assertTrue(any("is not one of asha's repositories" in e for e in errors))

    def test_a_github_project_needs_its_user_set(self):
        doc = json.loads(json.dumps(PERSONA))
        doc["rules"] = {}
        _, errors = persona.validate(doc)
        self.assertTrue(any("set rules.github_user" in e for e in errors))

    def test_bad_shapes_are_named(self):
        for doc, fragment in (
                ({**PERSONA, "name": ""}, "name is required"),
                ({**PERSONA, "summary": "x" * 901}, "summary is 901 characters"),
                ({**PERSONA, "rules": {"github_user": "asha", "projects_per_cv": 9}}, "projects_per_cv"),
                ({**PERSONA, "rules": {"github_user": "asha", "min_bullets": 4, "max_bullets": 3}}, "min_bullets"),
                ({**PERSONA, "rules": {"github_user": "asha", "line_fill": 1.5}}, "line_fill"),
                ({**PERSONA, "projects": [{**PERSONA["projects"][0], "readme": {"points": "x"}}]}, "readme points"),
                ({**PERSONA, "rules": {"github_user": "asha", "nope": 1}}, "rules may set only"),
                ({**PERSONA, "contact": {"links": [{"label": "x", "url": "http://a.example"}]}}, "https://"),
                ({**PERSONA, "summary": "two\nlines"}, "one line")):
            with self.subTest(fragment=fragment):
                _, errors = persona.validate(json.loads(json.dumps(doc)))
                self.assertTrue(any(fragment in e for e in errors), errors)

    def test_load_names_a_missing_file(self):
        with self.assertRaisesRegex(ValueError, "persona.py init"):
            persona.load(Path(tempfile.gettempdir()) / "no-such-persona.json")


README = """# voicebot

![build](https://img.shields.io/badge/build-passing-green)

A **voice agent** that books [appointments](https://example.com) over the phone.

## Features

- **Listens.** Streams the caller's speech to an LLM and speaks
  the answer back in under a second.

- Books the slot through the clinic's REST API, then confirms it by text.
- Short.

## Install

- Run the installer and copy your API key into the settings file.

## Usage

1. Open the dashboard and press Start.

## What it does

1. Hands the call to a person when it isn't sure what was asked.

```
- not a bullet, this is code
```

## Team

Asha Rao, Ravi Kumar
"""


class ReadmeTests(unittest.TestCase):
    def test_the_summary_and_feature_bullets_are_kept_and_steps_left_out(self):
        facts = persona.readme_facts(README)
        self.assertEqual(facts["summary"], "A voice agent that books appointments over the phone.")
        self.assertEqual(facts["points"], [
            "Listens. Streams the caller's speech to an LLM and speaks the answer back in under a second.",
            "Books the slot through the clinic's REST API, then confirms it by text.",
            "Hands the call to a person when it isn't sure what was asked."])
        self.assertTrue(facts["team"])

    def test_an_empty_or_odd_readme_gives_nothing(self):
        for text in ("", None, "# Title\n", "```\n- a\n```"):
            with self.subTest(text=text):
                self.assertEqual(persona.readme_facts(text), {"summary": "", "points": [], "team": False})

    def test_html_and_links_never_reach_a_point(self):
        facts = persona.readme_facts("## Features\n\n- <img src=x onerror=y> Built a [site](https://e.com) "
                                     "in React with server rendering.\n")
        self.assertEqual(facts["points"], ["Built a site in React with server rendering."])

    def test_readmes_come_through_the_api_and_a_missing_one_is_empty(self):
        repos = persona.repo_facts("asha", [repo("voicebot"), repo("bare"), repo("theirs", fork=True)])
        calls = []
        counts = persona.add_readmes("asha", repos, lambda name: persona.fetch_readme(
            "asha", name, opener_for([], calls, {"voicebot": README})))
        self.assertEqual(counts, {"readmes": 1, "readmes_missing": 1, "readmes_skipped": 0})
        self.assertEqual(len(repos[0]["readme"]["points"]), 3)
        self.assertEqual(repos[1]["readme"]["points"], [])
        self.assertNotIn("readme", repos[2])  # a fork you haven't unhidden isn't read
        self.assertEqual(calls[0].headers["Accept"], "application/vnd.github.raw+json")

    def test_a_rate_limit_stops_reading_and_keeps_what_you_had(self):
        doc = json.loads(json.dumps(PERSONA))
        doc["projects"][0]["readme"] = {"summary": "Kept.", "points": [], "team": False}

        def limited(name):
            raise ValueError("GitHub's rate limit was reached")
        repos = persona.repo_facts("asha", [repo("ragkit"), repo("other")])
        counts = persona.add_readmes("asha", repos, limited)
        self.assertEqual(counts["readmes_skipped"], 2)
        persona.merge_github(doc, repos)
        self.assertEqual(doc["projects"][0]["readme"]["summary"], "Kept.")

    def test_the_cli_reads_readmes_from_a_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, listing, folder = Path(tmp) / "persona.json", Path(tmp) / "repos.json", Path(tmp) / "readmes"
            folder.mkdir()
            (folder / "voicebot.md").write_text(README, encoding="utf-8")
            path.write_text(json.dumps(PERSONA), encoding="utf-8")
            listing.write_text(json.dumps([repo("ragkit"), repo("voicebot"), repo("asha")]), encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = persona.main(["github", "--user", "asha", "--persona", str(path), "--repos-json",
                                     str(listing), "--readmes", str(folder), "--write"], opener=opener_for([]))
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out.getvalue())["readmes"], 1)
            projects = {p["name"]: p for p in json.loads(path.read_text(encoding="utf-8"))["projects"]}
            self.assertTrue(projects["voicebot"]["readme"]["team"])
            self.assertTrue(projects["asha"]["hide"])  # your profile repository isn't a project


class GitHubTests(unittest.TestCase):
    def test_archived_and_foreign_repos_are_left_out_and_forks_marked(self):
        pages = [[repo("ragkit"), repo("forked", fork=True), repo("old", archived=True),
                  {**repo("theirs"), "html_url": "https://github.com/other/theirs", "owner": {"login": "other"}}]]
        found = persona.public_repos("asha", opener_for(pages))
        self.assertEqual([(r["name"], r["fork"]) for r in found], [("ragkit", False), ("forked", True)])
        self.assertEqual(found[0]["topics"], ["llm"])

    def test_a_new_fork_comes_in_hidden_and_stays_as_you_set_it(self):
        doc = json.loads(json.dumps(PERSONA))
        persona.merge_github(doc, persona.repo_facts("asha", [repo("ragkit"), repo("forked", fork=True)]))
        fork = doc["projects"][1]
        self.assertTrue(fork["hide"])
        fork["hide"] = False  # the user built on this fork
        persona.merge_github(doc, persona.repo_facts("asha", [repo("ragkit"), repo("forked", fork=True)]))
        self.assertFalse(doc["projects"][1]["hide"])

    def test_a_saved_listing_or_search_reply_can_stand_in_for_the_api(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, listing = Path(tmp) / "persona.json", Path(tmp) / "repos.json"
            path.write_text(json.dumps(PERSONA), encoding="utf-8")
            for shape in ([repo("ragkit"), repo("newone")], {"items": [repo("ragkit"), repo("newone")]}):
                listing.write_text(json.dumps(shape), encoding="utf-8")
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    code = persona.main(["github", "--user", "asha", "--persona", str(path),
                                         "--repos-json", str(listing), "--no-readmes"], opener=opener_for([]))
                self.assertEqual(code, 0)
                self.assertEqual(json.loads(out.getvalue())["added"], 1)

    def test_pages_are_followed_until_a_short_one(self):
        calls = []
        pages = [[repo(f"r{i}") for i in range(100)], [repo("last")]]
        found = persona.public_repos("asha", opener_for(pages, calls))
        self.assertEqual(len(found), 101)
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[0].full_url.startswith("https://api.github.com/users/asha/repos?"))

    def test_a_bad_user_name_makes_no_request(self):
        calls = []
        with self.assertRaises(ValueError):
            persona.public_repos("../admin", opener_for([], calls))
        self.assertEqual(calls, [])

    def test_rate_limit_and_missing_user_are_explained(self):
        def failing(code):
            def open_(request, timeout):
                raise urllib.error.HTTPError(request.full_url, code, "x", {}, None)
            return open_
        with self.assertRaisesRegex(ValueError, "no such user"):
            persona.public_repos("asha", failing(404))
        with self.assertRaisesRegex(ValueError, "rate limit"):
            persona.public_repos("asha", failing(403))

    def test_merge_keeps_your_words_and_refreshes_githubs(self):
        doc = json.loads(json.dumps(PERSONA))
        doc["projects"][0]["description"] = "old"
        doc["projects"].append({"name": "gone", "url": "https://github.com/asha/gone", "highlights": ["x"]})
        fresh = persona.public_repos("asha", opener_for([[repo("ragkit"), repo("newone")]]))
        counts = persona.merge_github(doc, fresh)
        self.assertEqual(counts, {"added": 1, "updated": 1, "hidden": 1})
        ragkit, gone, new = doc["projects"]
        self.assertEqual(ragkit["highlights"], ["Retrieval over 10k documents with hybrid search."])
        self.assertEqual(ragkit["description"], "ragkit description")
        self.assertTrue(gone["hide"])
        self.assertEqual(gone["highlights"], ["x"])  # hidden, never deleted
        self.assertEqual((new["name"], new["highlights"], new["hide"]), ("newone", [], False))
        self.assertEqual(persona.validate(doc)[1], [])

    def test_cli_reports_without_writing_unless_asked(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "persona.json"
            path.write_text(json.dumps(PERSONA), encoding="utf-8")
            before = path.read_text(encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = persona.main(["github", "--user", "asha", "--persona", str(path)],
                                    opener=opener_for([[repo("ragkit"), repo("newone")]]))
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out.getvalue())["written"], False)
            self.assertEqual(path.read_text(encoding="utf-8"), before)
            with contextlib.redirect_stdout(io.StringIO()):
                persona.main(["github", "--user", "asha", "--persona", str(path), "--write"],
                             opener=opener_for([[repo("ragkit"), repo("newone")]]))
            self.assertEqual(len(json.loads(path.read_text(encoding="utf-8"))["projects"]), 2)

    def test_cli_refuses_another_users_repos(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "persona.json"
            path.write_text(json.dumps(PERSONA), encoding="utf-8")
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code = persona.main(["github", "--user", "someone", "--persona", str(path)],
                                    opener=opener_for([[]]))
            self.assertEqual(code, 1)
            self.assertIn("not 'someone'", err.getvalue())


class IgnoredTests(unittest.TestCase):
    """The persona and its CVs are personal data: git must never pick them up."""

    def test_persona_and_cvs_are_gitignored(self):
        import shutil
        import subprocess
        if not shutil.which("git") or not (ROOT / ".git").exists():
            self.skipTest("not a git checkout")
        for path in ("persona.json", "cv/persona/acme_ml_intern/cv.pdf", "cv/persona/acme_ml_intern/cv.json"):
            with self.subTest(path=path):
                done = subprocess.run(["git", "check-ignore", "-q", path], cwd=ROOT)
                self.assertEqual(done.returncode, 0, f"{path} is not gitignored")
        done = subprocess.run(["git", "check-ignore", "-q", "persona.example.json"], cwd=ROOT)
        self.assertEqual(done.returncode, 1, "persona.example.json must stay tracked")


if __name__ == "__main__":
    unittest.main()
