"""Notion as the store the dashboard reads: one row per job, kept in step with seen_jobs.json.

The Notion API is a fake here: no test sends a request to Notion.
"""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import notion_store as ns  # noqa: E402

ENTRY = {
    "title": "ML Intern", "company": "Acme, Inc", "url": "https://jobs.lever.co/acme/1", "first_seen": "2026-12-20",
    "posted_date": "2026-12-19", "deadline": None, "fit": "high", "status": "new", "portal": "company-feeds",
    "location": "Bengaluru, India", "salary": "INR 60,000 per month", "filter_verdict": "pass",
    "remote_label": "remote_open", "fit_score": 82, "fit_matched": ["python", "sql"], "fit_missing": ["airflow"],
}


class FakeNotion:
    """Enough of the Notion API for the store: databases, queries, pages."""

    def __init__(self):
        self.databases, self.pages, self.calls = {}, {}, []
        self.next_id = 1
        self.page_size = 100
        self.refuse = set()  # keys whose writes Notion answers with a 400

    def _id(self):
        self.next_id += 1
        return f"00000000-0000-4000-8000-{self.next_id:012d}"

    def __call__(self, method, path, body=None):
        self.calls.append((method, path, body))
        answer = self._answer(method, path, body)
        return answer if isinstance(answer, ns.NotFound) else json.loads(json.dumps(answer))  # a copy, as over HTTP

    def _answer(self, method, path, body):
        if method == "POST" and path == "/databases":
            db = self._id()
            self.databases[db] = {"id": db, "url": f"https://www.notion.so/{db}",
                                  "properties": self._schema(body["properties"])}
            return self.databases[db]
        if method == "GET" and path.startswith("/databases/"):
            db = path.split("/")[2]
            return self.databases.get(db) or ns.NotFound()
        if method == "PATCH" and path.startswith("/databases/"):
            db = path.split("/")[2]
            self.databases[db]["properties"].update(self._schema(body["properties"]))
            return self.databases[db]
        if method == "POST" and path.endswith("/query"):
            db = path.split("/")[2]
            rows = [p for p in self.pages.values() if p["parent"]["database_id"] == db]
            start = int(body.get("start_cursor") or 0)
            end = start + self.page_size
            more = end < len(rows)
            return {"results": rows[start:end], "has_more": more, "next_cursor": str(end) if more else None}
        if body and ns.read_text(body.get("properties", {}).get("Key")) in self.refuse:
            raise ns.NotionError("Notion answered 400: body failed validation", 400)
        if method == "POST" and path == "/pages":
            page = {"id": self._id(), "parent": body["parent"], "properties": self._stored(body["properties"])}
            self.pages[page["id"]] = page
            return page
        if method == "PATCH" and path.startswith("/pages/"):
            page = self.pages[path.split("/")[2]]
            page["properties"].update(self._stored(body["properties"]))
            return page
        raise AssertionError(f"unexpected call {method} {path}")

    @staticmethod
    def _schema(props):
        """What Notion hands back for a database's columns: each names its type."""
        return {name: {"name": name, "type": next(iter(spec)), **spec} for name, spec in props.items()}

    @staticmethod
    def _stored(props):
        """What Notion hands back: rich text and titles gain plain_text."""
        out = {}
        for name, value in props.items():
            value = json.loads(json.dumps(value))
            for kind in ("title", "rich_text"):
                if kind in value:
                    for part in value[kind]:
                        part["plain_text"] = part["text"]["content"]
            out[name] = value
        return out

    def set_decision(self, key, decision):
        for page in self.pages.values():
            if ns.read_text(page["properties"]["Key"]) == key:
                page["properties"]["Decision"] = {"select": {"name": decision} if decision else None}


class Workspace:
    def __init__(self, seen):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.state = root / "job_scraper" / "seen_jobs.json"
        self.state.parent.mkdir(parents=True)
        self.state.write_text(json.dumps({"seen": seen}), encoding="utf-8")
        self.sync_state = root / "job_scraper" / "notion_store.json"
        self.api = FakeNotion()

    def store(self, **kwargs):
        return ns.NotionStore(self.api, state=self.state, sync_state=self.sync_state, sleep=lambda s: None, **kwargs)

    def seen(self):
        return json.loads(self.state.read_text(encoding="utf-8"))["seen"]

    def close(self):
        self.tmp.cleanup()


class PropertyTests(unittest.TestCase):
    def test_an_entry_becomes_typed_properties(self):
        props = ns.properties("acme_ml-intern", ENTRY)
        self.assertEqual(ns.read_text(props["Name"]), "ML Intern — Acme, Inc")
        self.assertEqual(props["Fit score"], {"number": 82})
        self.assertEqual(props["Filter verdict"], {"select": {"name": "pass"}})
        self.assertEqual(ns.read_text(props["Missing skills"]), "airflow")
        self.assertEqual(props["URL"], {"url": "https://jobs.lever.co/acme/1"})
        self.assertEqual(props["Deadline"], {"date": None})
        self.assertEqual(props["Posted"], {"date": {"start": "2026-12-19"}})

    def test_impossible_dates_are_left_out(self):
        for bad in ("2026-13-45", "２０２６-01-01", "2026-1-1", 20261201):
            self.assertEqual(ns._date(bad), {"date": None}, bad)
        self.assertEqual(ns._date("2026-02-28"), {"date": {"start": "2026-02-28"}})

    def test_text_is_cut_by_notion_s_count_which_counts_emoji_twice(self):
        cut = ns._cut("🚀" * 1500)
        self.assertEqual(len(cut.encode("utf-16-le")) // 2, 2000)
        self.assertEqual(ns._cut("short"), "short")

    def test_select_values_lose_commas_and_long_text_is_cut(self):
        props = ns.properties("k", dict(ENTRY, portal="a,b", location="x" * 5000))
        self.assertEqual(props["Source"], {"select": {"name": "a b"}})
        self.assertLessEqual(len(ns.read_text(props["Location"])), ns.MAX_TEXT)

    def test_a_url_that_is_not_http_is_left_out(self):
        self.assertEqual(ns.properties("k", dict(ENTRY, url="javascript:alert(1)"))["URL"], {"url": None})

    def test_a_row_reads_back_as_a_job(self):
        page = {"id": "p1", "properties": FakeNotion._stored(ns.properties("acme_ml-intern", ENTRY))}
        row = ns.row(page)
        self.assertEqual((row["key"], row["title"], row["company"], row["fit_score"]),
                         ("acme_ml-intern", "ML Intern", "Acme, Inc", 82))
        self.assertEqual(row["fit_missing"], ["airflow"])


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.ws = Workspace({"acme_ml-intern": dict(ENTRY),
                             "old_failed": dict(ENTRY, title="Sales", filter_verdict="fail")})
        self.addCleanup(self.ws.close)

    def test_setup_creates_the_database_once_under_the_given_page(self):
        store = self.ws.store()
        db = store.setup("https://www.notion.so/My-Jobs-0123456789abcdef0123456789abcdef")
        self.assertIn(db["id"], self.ws.api.databases)
        create = next(c for c in self.ws.api.calls if c[:2] == ("POST", "/databases"))
        self.assertEqual(create[2]["parent"], {"type": "page_id", "page_id": "01234567-89ab-cdef-0123-456789abcdef"})
        self.assertIn("Decision", create[2]["properties"])
        with self.assertRaisesRegex(ValueError, "already"):
            store.setup("0123456789abcdef0123456789abcdef")

    def test_a_page_link_in_any_form_notion_gives_finds_the_page(self):
        expected = "43e769f3-4d9e-81c6-b55c-c8fe011766df"
        for link in ("https://app.notion.com/p/43e769f34d9e81c6b55cc8fe011766df?pvs=204",
                     "https://www.notion.so/Job-search-43e769f34d9e81c6b55cc8fe011766df",
                     "https://www.notion.com/43e769f34d9e81c6b55cc8fe011766df",
                     "https://acme.notion.site/Jobs-43e769f34d9e81c6b55cc8fe011766df",
                     "43e769f3-4d9e-81c6-b55c-c8fe011766df"):
            self.assertEqual(ns.page_id_from(link), expected, link)
        for link in ("http://app.notion.com/p/43e769f34d9e81c6b55cc8fe011766df",
                     "https://app.notion.com.evil.test/p/43e769f34d9e81c6b55cc8fe011766df"):
            with self.assertRaises(ValueError, msg=link):
                ns.page_id_from(link)

    def test_setup_refuses_something_that_is_not_a_page_id(self):
        with self.assertRaisesRegex(ValueError, "page"):
            self.ws.store().setup("https://evil.example/page")

    def test_sync_without_setup_says_what_to_do(self):
        with self.assertRaisesRegex(ValueError, "setup"):
            self.ws.store().sync()

    def test_sync_creates_rows_for_jobs_that_did_not_fail_and_skips_unchanged_ones(self):
        store = self.ws.store()
        store.setup("0123456789abcdef0123456789abcdef")
        report = store.sync()
        self.assertEqual((report["created"], report["updated"], report["unchanged"]), (1, 0, 0))
        report = self.ws.store().sync()
        self.assertEqual((report["created"], report["updated"], report["unchanged"]), (0, 0, 1))

    def test_failed_jobs_sync_when_asked(self):
        store = self.ws.store(include_failed=True)
        store.setup("0123456789abcdef0123456789abcdef")
        self.assertEqual(store.sync()["created"], 2)

    def test_a_change_to_the_job_updates_its_row(self):
        self.ws.store().setup("0123456789abcdef0123456789abcdef")
        self.ws.store().sync()
        seen = self.ws.seen()
        seen["acme_ml-intern"]["fit_score"] = 40
        self.ws.state.write_text(json.dumps({"seen": seen}), encoding="utf-8")
        report = self.ws.store().sync()
        self.assertEqual(report["updated"], 1)
        page = next(iter(self.ws.api.pages.values()))
        self.assertEqual(page["properties"]["Fit score"], {"number": 40})

    def test_a_decision_made_in_notion_comes_back_and_one_made_locally_goes_out(self):
        self.ws.store().setup("0123456789abcdef0123456789abcdef")
        self.ws.store().sync()
        self.ws.api.set_decision("acme_ml-intern", "shortlist")
        report = self.ws.store().sync()
        self.assertEqual(report["decisions_pulled"], 1)
        self.assertEqual(self.ws.seen()["acme_ml-intern"]["user_decision"], "shortlist")
        seen = self.ws.seen()
        seen["acme_ml-intern"]["user_decision"] = "skip"
        self.ws.state.write_text(json.dumps({"seen": seen}), encoding="utf-8")
        self.ws.store().sync()
        page = next(iter(self.ws.api.pages.values()))
        self.assertEqual(page["properties"]["Decision"], {"select": {"name": "skip"}})

    def test_a_decision_value_that_is_not_ours_is_ignored(self):
        self.ws.store().setup("0123456789abcdef0123456789abcdef")
        self.ws.store().sync()
        self.ws.api.set_decision("acme_ml-intern", "maybe later")
        self.assertEqual(self.ws.store().sync()["decisions_pulled"], 0)
        self.assertNotIn("user_decision", self.ws.seen()["acme_ml-intern"])

    def test_rows_added_by_hand_are_left_alone(self):
        store = self.ws.store()
        db = store.setup("0123456789abcdef0123456789abcdef")["id"]
        self.ws.api("POST", "/pages", {"parent": {"database_id": db},
                                       "properties": {"Name": {"title": [{"text": {"content": "mine"}}]}}})
        self.ws.store().sync()
        self.assertEqual(len(self.ws.api.pages), 2)
        self.assertEqual(list(self.ws.store().view()), ["acme_ml-intern"])

    def test_a_deleted_database_is_reported(self):
        store = self.ws.store()
        db = store.setup("0123456789abcdef0123456789abcdef")["id"]
        del self.ws.api.databases[db]
        with self.assertRaisesRegex(ValueError, "no longer"):
            self.ws.store().sync()

    def test_missing_properties_are_added_to_an_older_database(self):
        store = self.ws.store()
        db = store.setup("0123456789abcdef0123456789abcdef")["id"]
        del self.ws.api.databases[db]["properties"]["Fit score"]
        self.ws.store().sync()
        self.assertIn("Fit score", self.ws.api.databases[db]["properties"])

    def _synced(self, **seen):
        self.ws.state.write_text(json.dumps({"seen": seen}), encoding="utf-8")
        self.ws.store().setup("0123456789abcdef0123456789abcdef")
        self.ws.store().sync()

    def _edit(self, key, **changes):
        seen = self.ws.seen()
        seen[key].update(changes)
        self.ws.state.write_text(json.dumps({"seen": seen}), encoding="utf-8")

    def test_every_page_of_a_large_database_is_read(self):
        self.ws.api.page_size = 2
        self._synced(**{f"job{i}": dict(ENTRY, title=f"Intern {i}") for i in range(5)})
        report = self.ws.store().sync()
        self.assertEqual((report["created"], report["unchanged"]), (0, 5))
        self.assertEqual(len(self.ws.store().view()), 5)

    def test_archived_rows_are_not_written_to(self):
        self._synced(a=dict(ENTRY))
        page = next(iter(self.ws.api.pages.values()))
        page["archived"] = True
        self._edit("a", fit_score=10)
        self.ws.store().sync()
        self.assertNotIn(("PATCH", f"/pages/{page['id']}"), [c[:2] for c in self.ws.api.calls])

    def test_a_decision_cleared_in_notion_is_cleared_here(self):
        self._synced(a=dict(ENTRY, user_decision="shortlist", user_decision_date="2026-12-20"))
        self.ws.api.set_decision("a", None)
        self.assertEqual(self.ws.store().sync()["decisions_pulled"], 1)
        self.assertNotIn("user_decision", self.ws.seen()["a"])
        self.assertNotIn("user_decision_date", self.ws.seen()["a"])

    def test_when_both_sides_changed_the_decision_notion_wins(self):
        self._synced(a=dict(ENTRY))
        self._edit("a", user_decision="skip")
        self.ws.api.set_decision("a", "shortlist")
        self.ws.store().sync()
        self.assertEqual(self.ws.seen()["a"]["user_decision"], "shortlist")
        page = next(iter(self.ws.api.pages.values()))
        self.assertEqual(page["properties"]["Decision"], {"select": {"name": "shortlist"}})

    def test_a_deleted_decision_column_does_not_wipe_local_decisions(self):
        self._synced(a=dict(ENTRY, user_decision="shortlist"))
        db = next(iter(self.ws.api.databases))
        del self.ws.api.databases[db]["properties"]["Decision"]
        for page in self.ws.api.pages.values():
            del page["properties"]["Decision"]
        report = self.ws.store().sync()
        self.assertEqual(report["decisions_pulled"], 0)
        self.assertIn("Decision", self.ws.api.databases[db]["properties"])
        page = next(iter(self.ws.api.pages.values()))
        self.assertEqual(page["properties"]["Decision"], {"select": {"name": "shortlist"}})  # pushed again
        self.assertEqual(self.ws.store().sync()["decisions_pulled"], 0)
        self.assertEqual(self.ws.seen()["a"]["user_decision"], "shortlist")

    def test_a_row_notion_refuses_is_counted_and_retried_while_the_rest_sync(self):
        self.ws.store().setup("0123456789abcdef0123456789abcdef")
        self.ws.api.refuse.add("acme_ml-intern")
        self.ws.state.write_text(json.dumps({"seen": {"acme_ml-intern": dict(ENTRY), "b": dict(ENTRY)}}),
                                 encoding="utf-8")
        report = self.ws.store().sync()
        self.assertEqual((report["created"], report["failed"]), (1, 1))
        self.assertIn("acme_ml-intern", report["errors"][0])
        self.ws.api.refuse.clear()
        self.assertEqual(self.ws.store().sync()["created"], 1)

    def test_a_row_deleted_during_a_sync_is_made_again_next_time(self):
        self._synced(a=dict(ENTRY))
        self._edit("a", fit_score=10)
        api = self.ws.api
        original = api.__class__.__call__

        def vanish(self_, method, path, body=None):
            if method == "PATCH" and path.startswith("/pages/"):
                return ns.NotFound()
            return original(self_, method, path, body)

        with mock.patch.object(FakeNotion, "__call__", vanish):
            self.assertEqual(self.ws.store().sync()["failed"], 1)
        saved = json.loads(self.ws.sync_state.read_text(encoding="utf-8"))
        self.assertNotIn("a", saved["rows"])  # forgotten, so the next sync writes it whatever its hash
        self.assertEqual(self.ws.store().sync()["updated"], 1)

    def test_a_decision_pulled_for_a_row_that_then_fails_to_write_is_not_pulled_again(self):
        self._synced(a=dict(ENTRY))
        self.ws.api.set_decision("a", "shortlist")
        self.ws.api.refuse.add("a")
        self.assertEqual(self.ws.store().sync()["failed"], 1)
        self.assertEqual(self.ws.seen()["a"]["user_decision"], "shortlist")
        self._edit("a", user_decision="skip")  # changed in the dashboard afterwards
        self.ws.api.refuse.clear()
        report = self.ws.store().sync()
        self.assertEqual(report["decisions_pulled"], 0)
        self.assertEqual(self.ws.seen()["a"]["user_decision"], "skip")

    def test_an_outage_mid_sync_stops_it_and_keeps_what_was_done(self):
        self._synced(a=dict(ENTRY), b=dict(ENTRY))
        self.ws.api.set_decision("a", "skip")
        self._edit("a", fit_score=1)
        self._edit("b", fit_score=1)
        store = self.ws.store()
        write, writes = store._write, []

        def write_then_fail(method, path, body):
            writes.append(path)
            if len(writes) > 1:
                raise ns.NotionError("could not reach Notion (timed out)")
            return write(method, path, body)

        store._write = write_then_fail
        with self.assertRaisesRegex(ns.NotionError, "could not reach"):
            store.sync()
        self.assertEqual(len(writes), 2)  # stopped at the first outage, not one try per row
        self.assertEqual(self.ws.seen()["a"]["user_decision"], "skip")
        self.assertEqual(self.ws.store().sync()["updated"], 1)  # only the row that didn't make it

    def test_a_synced_job_that_later_fails_the_filters_keeps_its_row_current(self):
        self._synced(a=dict(ENTRY))
        self._edit("a", filter_verdict="fail")
        self.assertEqual(self.ws.store().sync()["updated"], 1)
        page = next(iter(self.ws.api.pages.values()))
        self.assertEqual(page["properties"]["Filter verdict"], {"select": {"name": "fail"}})

    def test_a_decision_made_locally_during_a_sync_survives_it(self):
        self._synced(a=dict(ENTRY), b=dict(ENTRY))
        self.ws.api.set_decision("a", "skip")
        self._edit("b", fit_score=5)
        store = self.ws.store()
        write = store._write

        def write_and_decide(method, path, body):
            result = write(method, path, body)
            self._edit("b", user_decision="shortlist")  # the dashboard, meanwhile
            return result

        store._write = write_and_decide
        store.sync()
        seen = self.ws.seen()
        self.assertEqual((seen["a"]["user_decision"], seen["b"]["user_decision"]), ("skip", "shortlist"))

    def test_a_broken_seen_jobs_file_is_an_error_not_an_exit(self):
        self.ws.store().setup("0123456789abcdef0123456789abcdef")
        self.ws.state.write_text("{not json", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "not valid JSON"):
            self.ws.store().sync()



class ViewTests(unittest.TestCase):
    def setUp(self):
        self.ws = Workspace({"a": dict(ENTRY), "b": dict(ENTRY, title="Data Intern")})
        self.addCleanup(self.ws.close)
        self.ws.store().setup("0123456789abcdef0123456789abcdef")
        self.ws.store().sync()
        self.calls_before = len(self.ws.api.calls)

    def _edit(self, key, **changes):
        seen = self.ws.seen()
        seen[key].update(changes)
        self.ws.state.write_text(json.dumps({"seen": seen}), encoding="utf-8")

    def test_rows_read_from_notion_including_edits_made_there(self):
        page = next(p for p in self.ws.api.pages.values() if ns.read_text(p["properties"]["Key"]) == "a")
        page["properties"]["Location"] = {"rich_text": [{"plain_text": "Pune, India", "text": {"content": "x"}}]}
        jobs = self.ws.store().view()
        self.assertEqual(jobs["a"]["location"], "Pune, India")
        self.assertEqual(jobs["a"]["fit_matched"], ["python", "sql"])
        self.assertTrue(all(c[0] in ("GET",) or c[1].endswith("/query")
                            for c in self.ws.api.calls[self.calls_before:]))  # nothing written

    def test_a_job_changed_here_since_the_last_sync_shows_as_it_is_here(self):
        self._edit("a", fit_score=12)
        self.assertEqual(self.ws.store().view()["a"]["fit_score"], 12)

    def test_a_decision_made_in_notion_wins_as_the_next_sync_would_make_it(self):
        self._edit("a", fit_score=12, user_decision="skip")
        self.ws.api.set_decision("a", "shortlist")
        job = self.ws.store().view()["a"]
        self.assertEqual((job["fit_score"], job["user_decision"]), (12, "shortlist"))
        self.ws.store().sync()
        self.assertEqual(self.ws.seen()["a"]["user_decision"], "shortlist")

    def test_a_view_adds_no_missing_column(self):
        db = next(iter(self.ws.api.databases))
        del self.ws.api.databases[db]["properties"]["Fit score"]
        self.ws.store().view()
        self.assertNotIn("PATCH", [c[0] for c in self.ws.api.calls[self.calls_before:]])

    def test_without_a_decision_column_the_local_decision_shows_as_sync_would_push_it(self):
        self._edit("a", user_decision="skip")
        self.ws.store().sync()
        db = next(iter(self.ws.api.databases))
        del self.ws.api.databases[db]["properties"]["Decision"]
        self.assertEqual(self.ws.store().view()["a"]["user_decision"], "skip")

    def test_a_decision_value_that_is_not_ours_is_ignored_as_sync_ignores_it(self):
        self._edit("a", user_decision="skip")
        self.ws.store().sync()
        self.ws.api.set_decision("a", "maybe later")
        self.assertEqual(self.ws.store().view()["a"]["user_decision"], "skip")

    def test_a_pulled_decision_shows_with_the_local_row_sync_would_push(self):
        page = next(p for p in self.ws.api.pages.values() if ns.read_text(p["properties"]["Key"]) == "a")
        page["properties"]["Location"] = {"rich_text": [{"plain_text": "Pune", "text": {"content": "Pune"}}]}
        self.ws.api.set_decision("a", "shortlist")
        job = self.ws.store().view()["a"]
        self.assertEqual((job["user_decision"], job["location"]), ("shortlist", "Bengaluru, India"))

    def test_set_decision_writes_the_row_now_and_the_next_sync_keeps_it(self):
        self.assertTrue(self.ws.store().set_decision("a", "skip"))
        page = next(p for p in self.ws.api.pages.values() if ns.read_text(p["properties"]["Key"]) == "a")
        self.assertEqual(page["properties"]["Decision"], {"select": {"name": "skip"}})
        self._edit("a", user_decision="skip")
        report = self.ws.store().sync()
        self.assertEqual((report["decisions_pulled"], report["updated"]), (0, 1))
        self.assertEqual(self.ws.seen()["a"]["user_decision"], "skip")

    def test_set_decision_on_a_job_with_no_row_yet_waits_for_the_sync(self):
        self.assertFalse(self.ws.store().set_decision("never-synced", "skip"))
        with self.assertRaises(ValueError):
            self.ws.store().set_decision("a", "maybe")


class ApiTests(unittest.TestCase):
    def test_the_token_comes_from_the_environment_or_dotenv_never_an_argument(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / ".env"
            env.write_text("# secrets\nOTHER=1\nNOTION_TOKEN='ntn_fromfile_0123456789abcdef'\n", encoding="utf-8")
            with mock.patch.dict("os.environ", {}, clear=True):
                self.assertEqual(ns.find_token(env), "ntn_fromfile_0123456789abcdef")
            with mock.patch.dict("os.environ", {"NOTION_TOKEN": "ntn_env_0123456789abcdefghij"}):
                self.assertEqual(ns.find_token(env), "ntn_env_0123456789abcdefghij")
            with mock.patch.dict("os.environ", {}, clear=True):
                self.assertIsNone(ns.find_token(Path(tmp) / "missing.env"))

    def test_requests_go_to_the_notion_api_only_with_the_token_header(self):
        api = ns.NotionApi("ntn_secret", sleep=lambda s: None)
        seen = {}

        def opener(request, timeout):
            seen["url"], seen["auth"] = request.full_url, request.get_header("Authorization")
            seen["version"] = request.get_header("Notion-version")
            return io.BytesIO(b'{"ok": true}')

        api._urlopen = opener
        self.assertEqual(api("GET", "/databases/abc"), {"ok": True})
        self.assertEqual(seen["url"], "https://api.notion.com/v1/databases/abc")
        self.assertEqual(seen["auth"], "Bearer ntn_secret")
        self.assertEqual(seen["version"], ns.NOTION_VERSION)
        with self.assertRaises(ValueError):
            api("GET", "https://evil.example/x")

    def test_an_error_never_shows_the_token(self):
        api = ns.NotionApi("ntn_secret", sleep=lambda s: None)

        def opener(request, timeout):
            raise ns.urllib.error.HTTPError(request.full_url, 401, "Unauthorized", {},
                                            io.BytesIO(b'{"message": "API token is invalid."}'))

        api._urlopen = opener
        with self.assertRaises(ns.NotionError) as ctx:
            api("GET", "/databases/abc")
        self.assertIn("API token is invalid", str(ctx.exception))
        self.assertNotIn("ntn_secret", str(ctx.exception))

    def test_rate_limits_are_retried(self):
        api = ns.NotionApi("t", sleep=lambda s: None)
        answers = [ns.urllib.error.HTTPError("u", 429, "slow", {"Retry-After": "1"}, io.BytesIO(b"{}")),
                   io.BytesIO(b'{"ok": 1}')]

        def opener(request, timeout):
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        api._urlopen = opener
        self.assertEqual(api("GET", "/databases/abc"), {"ok": 1})

    def _api(self, *answers):
        waits = []
        api = ns.NotionApi("t", sleep=waits.append)
        answers = list(answers)

        def opener(request, timeout):
            answer = answers.pop(0)
            if isinstance(answer, BaseException):
                raise answer
            return io.BytesIO(answer)

        api._urlopen = opener
        return api, waits, answers

    def test_retry_after_is_honoured_within_limits(self):
        api, waits, _ = self._api(
            ns.urllib.error.HTTPError("u", 429, "slow", {"Retry-After": "7"}, io.BytesIO(b"{}")),
            ns.urllib.error.HTTPError("u", 429, "slow", {"Retry-After": "-3"}, io.BytesIO(b"{}")),
            ns.urllib.error.HTTPError("u", 429, "slow", {"Retry-After": "999"}, io.BytesIO(b"{}")),
            b'{"ok": 1}')
        self.assertEqual(api("GET", "/databases/abc"), {"ok": 1})
        self.assertEqual(waits, [7.0, 0.0, 30.0])

    def test_a_create_is_not_repeated_after_an_answer_that_may_have_come_too_late(self):
        for failure in (ns.urllib.error.HTTPError("u", 503, "down", {}, io.BytesIO(b"{}")),
                        ns.urllib.error.URLError("timed out"), ns.http.client.IncompleteRead(b"")):
            api, waits, left = self._api(failure, b'{"id": "x"}')
            with self.assertRaises(ns.NotionError):
                api("POST", "/pages", {})
            self.assertEqual((waits, len(left)), ([], 1), failure)

    def test_reads_are_repeated_after_network_errors(self):
        api, waits, _ = self._api(ns.http.client.RemoteDisconnected("gone"), b'{"results": []}')
        self.assertEqual(api("POST", "/databases/abc/query", {}), {"results": []})
        api, _, _ = self._api(*[ns.urllib.error.URLError("no route")] * ns.MAX_ATTEMPTS)
        with self.assertRaisesRegex(ns.NotionError, "could not reach Notion"):
            api("GET", "/databases/abc")

    def test_replies_that_are_not_a_json_object_or_too_large_are_errors(self):
        for reply in (b"[1, 2]", b"<html>", b"x" * (ns.MAX_BYTES + 1)):
            api, _, _ = self._api(reply)
            with self.assertRaises(ns.NotionError):
                api("GET", "/databases/abc")

    def test_a_request_python_refuses_to_send_is_reported_without_its_headers(self):
        api, _, _ = self._api(ValueError("Invalid header value b'Bearer ntn_secret'"))
        with self.assertRaises(ns.NotionError) as ctx:
            api("GET", "/databases/abc")
        self.assertNotIn("ntn_secret", str(ctx.exception))

    def test_redirects_are_never_followed(self):
        api = ns.NotionApi("t")
        handlers = api._urlopen.__self__.handlers
        self.assertTrue(any(isinstance(h, ns._NoRedirect) for h in handlers))
        self.assertIsNone(ns._NoRedirect().redirect_request(None, None, 302, "Found", {}, "http://evil.example/"))

    def test_a_token_that_is_not_shaped_like_one_is_refused_without_showing_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / ".env"
            for value in ("ntn_abcdefghijklmnop\rqrstuvwxyz", "short"):
                with mock.patch.dict("os.environ", {"NOTION_TOKEN": value}):
                    with self.assertRaises(ValueError) as ctx:
                        ns.find_token(env)
                    self.assertNotIn(value.strip(), str(ctx.exception))
            env.write_text("NOTION_TOKEN=ntn_0123456789abcdefghij # my workspace\n", encoding="utf-8")
            with mock.patch.dict("os.environ", {}, clear=True):
                self.assertEqual(ns.find_token(env), "ntn_0123456789abcdefghij")


class CliTests(unittest.TestCase):
    def test_without_a_token_the_cli_says_how_to_get_one(self):
        err = io.StringIO()
        with mock.patch.dict("os.environ", {}, clear=True), mock.patch.object(ns, "DOTENV", Path("/no/.env")):
            with contextlib.redirect_stderr(err):
                self.assertEqual(ns.main(["sync"]), 1)
        self.assertIn("NOTION_TOKEN", err.getvalue())
        self.assertIn("notion.so/my-integrations", err.getvalue())

    def test_a_sync_waits_for_no_one_while_a_pipeline_run_holds_the_lock(self):
        import pipeline
        with tempfile.TemporaryDirectory() as tmp:
            lock = Path(tmp) / "pipeline.lock"
            err = io.StringIO()
            with mock.patch.object(pipeline, "LOCK", lock), mock.patch.object(ns, "find_token", return_value="t"), \
                    mock.patch.object(ns.NotionStore, "sync", side_effect=AssertionError("synced")), \
                    pipeline.RunLock(lock), contextlib.redirect_stderr(err):
                self.assertEqual(ns.main(["sync"]), 1)
            self.assertIn("already running", err.getvalue())

    def test_a_sync_holds_the_lock_while_it_runs(self):
        import pipeline
        with tempfile.TemporaryDirectory() as tmp:
            lock = Path(tmp) / "pipeline.lock"

            def sync(store):
                with self.assertRaises(pipeline.Busy):
                    pipeline.RunLock(lock).__enter__()
                return {"created": 0}

            with mock.patch.object(pipeline, "LOCK", lock), mock.patch.object(ns, "find_token", return_value="t"), \
                    mock.patch.object(ns.NotionStore, "sync", sync), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(ns.main(["sync"]), 0)


if __name__ == "__main__":
    unittest.main()
