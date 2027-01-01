"""The background worker: one light loop that runs the search when due and answers queued jobs."""

import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import notion_store  # noqa: E402
import worker  # noqa: E402

NOW = datetime(2027, 1, 2, 9, 0, tzinfo=timezone.utc)


class FakeStore:
    def __init__(self, queued=()):
        self._queued = list(queued)
        self.answers, self.synced = [], 0

    def queued(self):
        return self._queued

    def answer(self, page_id, status, result="", upload_id=None):
        self.answers.append((page_id, status, result, upload_id))

    def sync(self):
        self.synced += 1

    def view(self):
        return {}


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.settings, self.state = base / "pipeline_settings.json", base / "worker_state.json"
        self.settings.write_text(json.dumps({"worker": {"poll_minutes": 30, "pipeline_every_hours": 12}}),
                                 encoding="utf-8")

    def tick(self, store=None, searched=None, handler=None, **kw):
        runs = searched if searched is not None else []
        return worker.tick(NOW, settings_path=self.settings, state_path=self.state,
                           make_store=(lambda: store), run_pipeline=lambda: runs.append(1) or {"candidates": 5},
                           handler=handler or (lambda r, s, c: ("done", f"did {r['request']}", None)), **kw)


class SettingsTests(Fixture):
    def test_settings_come_from_the_file_and_bad_values_fall_back_to_the_defaults(self):
        self.assertEqual(worker.worker_settings(self.settings)["poll_minutes"], 30)
        self.settings.write_text(json.dumps({"worker": {"poll_minutes": 1, "max_memory_mb": True}}), encoding="utf-8")
        self.assertEqual(worker.worker_settings(self.settings), worker.DEFAULTS)
        self.assertEqual(worker.worker_settings(Path(self.tmp.name) / "missing.json"), worker.DEFAULTS)

    def test_the_pipeline_settings_check_the_worker_block(self):
        import pipeline
        base = pipeline._merge(pipeline.DEFAULT_SETTINGS, {"queries": ["intern"]})
        pipeline.validate_settings(base)
        for bad in ({"poll_minutes": 2}, {"pipeline_every_hours": 0}, {"max_memory_mb": 10}, {"shell": "x"}):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "worker"):
                pipeline.validate_settings(pipeline._merge(base, {"worker": bad}))


class TickTests(Fixture):
    def test_the_search_runs_when_due_and_not_again_until_its_hours_pass(self):
        runs = []
        self.assertEqual(self.tick(searched=runs)["pipeline"], {"candidates": 5})
        worker.tick(NOW + timedelta(hours=11), settings_path=self.settings, state_path=self.state,
                    make_store=lambda: None, run_pipeline=lambda: runs.append(1) or {})
        self.assertEqual(len(runs), 1)
        worker.tick(NOW + timedelta(hours=12), settings_path=self.settings, state_path=self.state,
                    make_store=lambda: None, run_pipeline=lambda: runs.append(1) or {})
        self.assertEqual(len(runs), 2)

    def test_search_now_runs_it_even_when_it_isnt_due(self):
        runs = []
        self.tick(searched=runs)
        self.tick(searched=runs, search=True)
        self.assertEqual(len(runs), 2)

    def test_queued_requests_are_marked_running_then_answered_and_synced(self):
        store = FakeStore([{"page_id": "p1", "key": "a", "request": "Build CV", "note": ""},
                           {"page_id": "p2", "key": "b", "request": "Draft cold email", "note": ""}])
        with mock.patch.object(worker, "_settings", return_value={}):
            report = self.tick(store)
        self.assertEqual([a[:2] for a in store.answers], [("p1", "running"), ("p1", "done"),
                                                         ("p2", "running"), ("p2", "done")])
        self.assertEqual((report["requests"], store.synced), (2, 1))

    def test_a_failed_job_is_answered_as_failed_and_the_rest_still_run(self):
        store = FakeStore([{"page_id": "p1", "key": "a", "request": "Build CV", "note": ""},
                           {"page_id": "p2", "key": "b", "request": "Build CV", "note": ""}])

        def handler(request, s, c):
            return ("failed", "no such lead", None) if request["key"] == "a" else ("done", "ok", None)
        with mock.patch.object(worker, "_settings", return_value={}):
            report = self.tick(store, handler=handler)
        self.assertEqual((report["requests"], report["failed"]), (2, 1))
        self.assertIn(("p1", "failed", "no such lead", None), store.answers)

    def test_a_failed_search_or_notion_doesnt_stop_the_tick(self):
        class Down(FakeStore):
            def queued(self):
                raise notion_store.NotionError("could not reach Notion")

        def broken():
            raise RuntimeError("portal down")
        report = worker.tick(NOW, settings_path=self.settings, state_path=self.state, make_store=Down,
                             run_pipeline=broken)
        self.assertEqual(len(report["errors"]), 2)
        self.assertNotIn("last_pipeline", json.loads(self.state.read_text()))  # tried again next tick

    def test_without_notion_only_the_search_runs(self):
        report = self.tick(None)
        self.assertEqual((report["requests"], report["errors"]), (0, []))


class RunnerTests(unittest.TestCase):
    def test_a_fresh_runner_gets_the_requested_jobs_from_notion(self):
        class Store(FakeStore):
            def view(self):
                return {"acme": {"key": "acme", "title": "AI Intern", "company": "Acme", "filter_verdict": "pass",
                                 "fit_matched": ["python"], "fit_missing": ["rust"], "page_url": "x"}}
        with tempfile.TemporaryDirectory() as tmp:
            seen = Path(tmp) / "seen_jobs.json"
            self.assertEqual(worker.hydrate(Store(), ["acme", "gone"], seen), 1)
            entry = json.loads(seen.read_text())["seen"]["acme"]
            self.assertEqual((entry["company"], entry["fit_skills_found"]), ("Acme", ["python", "rust"]))
            self.assertNotIn("page_url", entry)
            self.assertEqual(worker.hydrate(Store(), ["acme"], seen), 0)  # already here: no Notion read

    def test_settings_files_come_from_secrets_and_never_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "job_filters.json").write_text('{"mine": true}', encoding="utf-8")
            env = {"PERSONA_JSON": '{"name": "A"}', "JOB_FILTERS_JSON": '{"theirs": true}'}
            self.assertEqual(worker.files_from_env(env, root), ["persona.json"])
            self.assertEqual(json.loads((root / "job_filters.json").read_text()), {"mine": True})
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "PERSONA_JSON isn't valid JSON") as cm:
                worker.files_from_env({"PERSONA_JSON": "secret-looking {"}, Path(tmp))
            self.assertNotIn("secret-looking", str(cm.exception))
            with self.assertRaisesRegex(ValueError, "PERSONA_JSON is missing"):
                worker.files_from_env({}, Path(tmp))


class HandleTests(unittest.TestCase):
    def test_a_job_that_raises_is_a_failed_answer(self):
        with mock.patch.object(worker, "build_cv", side_effect=LookupError("'no such lead'")):
            self.assertEqual(worker.handle({"request": "Build CV", "key": "x"}, None, {}),
                             ("failed", "no such lead", None))

    def test_a_referral_passes_the_name_from_the_note(self):
        with mock.patch.object(worker, "draft_message", return_value="To: Ravi") as draft:
            self.assertEqual(worker.handle({"request": "Ask for a referral", "key": "x", "note": "Ravi"}, None, {}),
                             ("done", "To: Ravi", None))
        draft.assert_called_once_with("x", "referral", "Ravi", {})


class ServiceTests(unittest.TestCase):
    def test_the_launchd_agent_runs_at_low_priority_and_escapes_paths(self):
        text = worker.launchd_plist(Path("/Users/me/R&D <x>"), "/usr/bin/python3")
        self.assertIn("R&amp;D &lt;x&gt;", text)
        self.assertIn("<key>KeepAlive</key><true/>", text)
        self.assertIn("<key>ProcessType</key><string>Background</string>", text)

    def test_the_systemd_unit_has_a_hard_memory_cap(self):
        text = worker.systemd_unit(Path("/srv/ai job search"), "/usr/bin/python3", 256)
        self.assertIn("MemoryMax=256M", text)
        self.assertIn('WorkingDirectory="/srv/ai job search"', text)
        self.assertIn("Restart=always", text)

    def test_up_starts_one_worker_and_down_stops_it(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(worker, "PID", Path(tmp) / "worker.pid"), \
                mock.patch.object(worker, "LOG", Path(tmp) / "worker.log"), \
                mock.patch.object(worker, "_service_path", return_value=Path(tmp) / "none.plist"), \
                mock.patch.object(worker, "worker_settings", return_value=dict(worker.DEFAULTS)):
            started = []
            proc = mock.Mock(pid=4242)
            said = worker.up(popen=lambda *a, **k: started.append(a[0]) or proc, system="Darwin")
            self.assertIn("pid 4242", said)
            self.assertEqual(started[0][-1], "run")
            with mock.patch.object(worker, "_running", return_value=4242), mock.patch.object(worker.os, "kill") as kill:
                self.assertIn("already running", worker.up(popen=lambda *a, **k: proc, system="Darwin"))
                self.assertIn("stopped pid 4242", worker.down(system="Darwin"))
                kill.assert_called_once()
            self.assertFalse((Path(tmp) / "worker.pid").exists())

    def test_always_installs_the_service_and_down_removes_it(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(worker, "_service_path", return_value=Path(tmp) / "agent.plist"), \
                mock.patch.object(worker, "PID", Path(tmp) / "worker.pid"), \
                mock.patch.object(worker, "worker_settings", return_value=dict(worker.DEFAULTS)):
            calls = []
            worker.up(always=True, run=lambda cmd, **k: calls.append(cmd), system="Darwin")
            self.assertTrue((Path(tmp) / "agent.plist").exists())
            self.assertEqual(calls[-1][:3], ["launchctl", "load", "-w"])
            self.assertIn("removed the service", worker.down(run=lambda cmd, **k: calls.append(cmd), system="Darwin"))
            self.assertFalse((Path(tmp) / "agent.plist").exists())

    def test_always_on_windows_says_what_to_do_instead(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(worker, "_service_path", return_value=Path(tmp) / "x"), \
                mock.patch.object(worker, "worker_settings", return_value=dict(worker.DEFAULTS)):
            with self.assertRaisesRegex(ValueError, "make up instead"):
                worker.up(always=True, run=lambda *a, **k: None, system="Windows")


class QueueTests(unittest.TestCase):
    """The Notion side: the request columns and what a queued row looks like."""

    def store(self, reply):
        calls = []

        def api(method, path, body=None):
            calls.append((method, path, body))
            if path.startswith("/databases/") and method == "GET":
                return {"properties": {n: {"type": k} for n, k in notion_store.PROPERTIES.items()}}
            return reply
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        state = Path(tmp.name) / "sync.json"
        state.write_text(json.dumps({"database_id": "db1", "rows": {}}), encoding="utf-8")
        return notion_store.NotionStore(api, sync_state=state, sleep=lambda s: None), calls

    def test_the_request_columns_are_added_and_queued_rows_read(self):
        page = {"id": "p1", "properties": {
            "Key": {"type": "rich_text", "rich_text": [{"plain_text": "acme_intern"}]},
            "Request": {"type": "select", "select": {"name": "Ask for a referral"}},
            "Request note": {"type": "rich_text", "rich_text": [{"plain_text": "Ravi"}]}}}
        junk = {"id": "p2", "properties": {"Request": {"type": "select", "select": {"name": "Delete everything"}},
                                           "Key": {"type": "rich_text", "rich_text": [{"plain_text": "x"}]}}}
        store, calls = self.store({"results": [page, junk]})
        self.assertEqual(store.queued(), [{"page_id": "p1", "key": "acme_intern", "request": "Ask for a referral",
                                           "note": "Ravi"}])
        added = next(body for m, p, body in calls if m == "PATCH")["properties"]
        self.assertEqual(set(added), set(notion_store.REQUEST_PROPERTIES))

    def test_an_answer_writes_status_result_and_the_cv_file(self):
        store, calls = self.store({})
        store.answer("p1", "done", "CV built", upload_id="0123456789abcdef0123456789abcdef")
        props = calls[-1][2]["properties"]
        self.assertEqual(props["Request status"], {"select": {"name": "done"}})
        self.assertEqual(props["CV file"]["files"][0]["file_upload"]["id"], "0123456789abcdef0123456789abcdef")
        with self.assertRaises(ValueError):
            store.answer("p1", "deleted")


if __name__ == "__main__":
    unittest.main()
