"""The hosted dashboard: a password, a signed cookie, Notion only, and slow work queued for the worker."""

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import hosted  # noqa: E402
import notion_store  # noqa: E402

ENV = {"NOTION_TOKEN": "secret_" + "x" * 30, "NOTION_DATABASE_ID": "db1",
       "DASHBOARD_PASSWORD": "a long password 1", "SESSION_SECRET": "s" * 40}
ORIGIN = {"Origin": "https://jobs.example.vercel.app", "Host": "jobs.example.vercel.app",
          "Content-Type": "application/json"}


def page(key, **props):
    text = lambda v: {"type": "rich_text", "rich_text": [{"plain_text": v}]}  # noqa: E731
    out = {"Key": text(key), "Title": text("AI Intern"), "Company": text("Acme"),
           "Filter verdict": {"type": "select", "select": {"name": "pass"}}}
    for name, value in props.items():
        out[name] = {"type": "select", "select": {"name": value}} if name in ("Request", "Request status", "Decision") \
            else text(value)
    return {"id": f"page-{key}", "url": f"https://www.notion.so/{key}", "properties": out}


class FakeNotion:
    def __init__(self, pages):
        self.pages, self.calls = pages, []

    def __call__(self, method, path, body=None):
        self.calls.append((method, path, body))
        if method == "GET":
            return {"properties": {n: {"type": k} for n, k in
                                   {**notion_store.PROPERTIES, **notion_store.REQUEST_PROPERTIES}.items()}}
        if path.endswith("/query"):
            wanted = ((body or {}).get("filter") or {}).get("rich_text", {}).get("equals")
            found = [p for p in self.pages if wanted is None or
                     p["properties"]["Key"]["rich_text"][0]["plain_text"] == wanted]
            return {"results": found, "has_more": False}
        return {"id": "ok"}


class HostedTests(unittest.TestCase):
    def setUp(self):
        self.notion = FakeNotion([page("acme_ai"), page("beta_ml", **{"Request": "Build CV",
                                                                        "Request status": "running"})])
        self.app = hosted.Hosted(env=ENV, make_api=lambda: self.notion, clock=lambda: 1_000_000, sleep=lambda s: None)

    def call(self, method, path, body=None, headers=None, cookie=None):
        heads = dict(ORIGIN, **(headers or {}))
        if cookie:
            heads["Cookie"] = f"{hosted.COOKIE}={cookie}"
        raw = json.dumps(body).encode() if body is not None else b""
        status, extra, out = self.app.handle(method, path, heads, raw)
        return int(status), extra, json.loads(out)

    def login(self):
        status, extra, _ = self.call("POST", "/api/login", {"password": ENV["DASHBOARD_PASSWORD"]})
        self.assertEqual(status, 200)
        cookie = extra["Set-Cookie"]
        for flag in ("HttpOnly", "Secure", "SameSite=Strict"):
            self.assertIn(flag, cookie)
        return cookie.split(";")[0].split("=", 1)[1]

    def test_nothing_is_served_before_sign_in_and_a_wrong_password_is_refused(self):
        self.assertEqual(self.call("GET", "/api/state")[0], 401)
        self.assertEqual(self.call("POST", "/api/login", {"password": "guess"})[0], 401)
        self.assertEqual(self.call("GET", "/api/state", cookie="123.forged")[0], 401)

    def test_a_session_expires_and_cant_be_forged_with_another_secret(self):
        good = hosted.make_session(ENV["SESSION_SECRET"], 1_000_000)
        self.assertTrue(hosted.valid_session(good, ENV["SESSION_SECRET"], 1_000_000))
        self.assertFalse(hosted.valid_session(good, ENV["SESSION_SECRET"], 1_000_000 + 13 * 3600))
        self.assertFalse(hosted.valid_session(hosted.make_session("t" * 40, 1_000_000), ENV["SESSION_SECRET"],
                                              1_000_000))

    def test_writes_must_come_from_the_page_itself(self):
        cookie = self.login()
        status, _, body = self.call("POST", "/api/queue", {"key": "acme_ai", "request": "Build CV"},
                                    headers={"Origin": "https://evil.example"}, cookie=cookie)
        self.assertEqual(status, 403, body)

    def test_a_missing_setting_is_named_and_nothing_else_runs(self):
        app = hosted.Hosted(env={**ENV, "SESSION_SECRET": "short"}, make_api=lambda: self.notion)
        status, _, out = app.handle("GET", "/api/state", ORIGIN, b"")
        self.assertEqual(int(status), 503)
        self.assertIn("SESSION_SECRET", json.loads(out)["error"])
        self.assertNotIn("short", json.loads(out)["error"])

    def test_state_is_the_notion_leads_with_their_requests_and_decisions_allowed(self):
        cookie = self.login()
        status, _, state = self.call("GET", "/api/state", cookie=cookie)
        self.assertEqual(status, 200, state)
        self.assertTrue(state["hosted"])
        by = {lead["key"]: lead for lead in state["leads"]}
        self.assertEqual(set(by), {"acme_ai", "beta_ml"})
        self.assertEqual((by["beta_ml"]["request"], by["beta_ml"]["request_status"]), ("Build CV", "running"))
        self.assertFalse(by["acme_ai"]["only_in_notion"])

    def test_queueing_work_marks_the_row_and_a_waiting_row_isnt_queued_twice(self):
        cookie = self.login()
        status, _, out = self.call("POST", "/api/queue", {"key": "acme_ai", "request": "Ask for a referral",
                                                          "note": "Ravi"}, cookie=cookie)
        self.assertEqual((status, out["request_status"]), (200, "queued"))
        patch = [c for c in self.notion.calls if c[0] == "PATCH" and c[1] == "/pages/page-acme_ai"][-1][2]
        self.assertEqual(patch["properties"]["Request status"], {"select": {"name": "queued"}})
        self.assertEqual(patch["properties"]["Request note"]["rich_text"][0]["text"]["content"], "Ravi")
        status, _, out = self.call("POST", "/api/queue", {"key": "beta_ml", "request": "Build CV"}, cookie=cookie)
        self.assertEqual(status, 400)
        self.assertIn("already has a request", out["error"])
        self.assertEqual(self.call("POST", "/api/queue", {"key": "acme_ai", "request": "Send email"},
                                   cookie=cookie)[0], 400)
        self.assertEqual(self.call("POST", "/api/queue", {"key": "nope", "request": "Build CV"}, cookie=cookie)[0], 404)

    def test_a_decision_goes_straight_to_the_row(self):
        cookie = self.login()
        status, _, out = self.call("POST", "/api/leads/decision", {"key": "acme_ai", "decision": "shortlist"},
                                   cookie=cookie)
        self.assertEqual((status, out["user_decision"]), (200, "shortlist"))
        self.assertEqual(self.call("POST", "/api/leads/decision", {"key": "acme_ai", "decision": "delete"},
                                   cookie=cookie)[0], 400)

    def test_notion_down_says_so_without_a_traceback(self):
        def down(*a, **k):
            raise notion_store.NotionError("could not reach Notion (timeout)")
        app = hosted.Hosted(env=ENV, make_api=lambda: down, clock=lambda: 1_000_000)
        cookie = hosted.make_session(ENV["SESSION_SECRET"], 1_000_000)
        status, _, out = app.handle("POST", "/api/queue", {**ORIGIN, "Cookie": f"{hosted.COOKIE}={cookie}"},
                                    json.dumps({"key": "a", "request": "Build CV"}).encode())
        self.assertEqual(int(status), 502)
        self.assertIn("could not reach Notion", json.loads(out)["error"])


class BuildTests(unittest.TestCase):
    def test_the_vercel_folder_gets_code_and_the_page_never_personal_files(self):
        import tempfile
        import vercel_build
        with tempfile.TemporaryDirectory() as tmp:
            report = vercel_build.build(Path(tmp))
            self.assertIn("hosted", report["modules"])
            self.assertIn("index.html", report["files"])
            html = (Path(tmp) / "public" / "index.html").read_text(encoding="utf-8")
            self.assertNotIn("__TOKEN__", html)
            names = {p.name for p in Path(tmp).rglob("*")}
            self.assertFalse(names & vercel_build.PRIVATE)
        self.assertTrue((ROOT / "vercel" / "api" / "index.py").is_file())


if __name__ == "__main__":
    unittest.main()
