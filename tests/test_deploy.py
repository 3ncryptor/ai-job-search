"""make deploy: each mode's steps, with your values filled in, and the laptop started only when asked."""

import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import deploy  # noqa: E402
import worker  # noqa: E402


def answers(*given):
    it = iter(given)
    return lambda prompt: next(it)


class DeployTests(unittest.TestCase):
    def run_main(self, argv, read=None):
        started = []
        with redirect_stdout(io.StringIO()) as out:
            code = deploy.main(argv, read=read or answers(), up=lambda i, a: started.append((i, a)) or "started")
        return code, out.getvalue(), started

    def test_the_laptop_asks_how_often_and_whether_to_keep_it_running(self):
        code, out, started = self.run_main([], answers("1", "30", "y"))
        self.assertEqual((code, started), (0, [(30, True)]))
        self.assertIn("every 30 minutes", out)
        self.assertIn("removes the service", out)

    def test_an_interval_out_of_range_or_a_bad_pick_is_refused(self):
        self.assertEqual(self.run_main([], answers("1", "2"))[0], 1)
        self.assertEqual(self.run_main([], answers("9"))[0], 1)

    def test_vercel_names_the_four_secrets_and_the_upload_is_only_the_vercel_folder(self):
        text = "\n".join(deploy.steps("vercel", db="db1"))
        for needle in ("NOTION_TOKEN", "NOTION_DATABASE_ID (db1)", "DASHBOARD_PASSWORD", "SESSION_SECRET",
                       "make vercel"):
            self.assertIn(needle, text)

    def test_github_starts_nothing_and_says_which_secrets_are_yours_to_set(self):
        code, out, started = self.run_main(["github"])
        self.assertEqual((code, started), (0, []))
        for needle in ("private copy", "claude setup-token", "CLAUDE_CODE_OAUTH_TOKEN", "PERSONA_JSON",
                       "NOTION_DATABASE_ID", "60 days"):
            self.assertIn(needle, out)

    def test_vps_and_claude_steps_name_the_memory_cap_and_the_hosts_to_allow(self):
        vps = "\n".join(deploy.steps("vps", 30, repo="me/r", db="db1"))
        self.assertIn("MemoryMax", vps)
        self.assertIn("NOTION_DATABASE_ID=db1", vps)
        self.assertIn("make up ALWAYS=1 INTERVAL=30", vps)
        cloud = "\n".join(deploy.steps("claude", repo="me/r", db="db1"))
        self.assertIn("api.notion.com", cloud)
        self.assertIn("deploy/claude-cloud-setup.sh", cloud)
        self.assertTrue((ROOT / "deploy" / "claude-cloud-setup.sh").is_file())

    def test_the_repo_name_comes_from_the_git_remote(self):
        fake = lambda *a, **k: type("R", (), {"stdout": "git@github.com:me/private-search.git\n"})()  # noqa: E731
        self.assertEqual(deploy._repo(fake), "me/private-search")


class WorkflowTests(unittest.TestCase):
    def test_the_worker_workflow_refuses_a_public_repo_and_reads_only_secrets(self):
        text = (ROOT / ".github" / "workflows" / "worker.yml").read_text(encoding="utf-8")
        self.assertIn("!github.event.repository.private", text)
        self.assertIn("permissions:\n  contents: read", text)
        self.assertIn("persist-credentials: false", text)
        self.assertNotIn("upload-artifact", text)
        for name in ("CLAUDE_CODE_OAUTH_TOKEN", "NOTION_TOKEN", "PERSONA_JSON"):
            self.assertIn("secrets." + name, text)
        for var in worker.ENV_FILES:
            self.assertIn(f"{var}: ${{{{ secrets.{var} }}}}", text)


if __name__ == "__main__":
    unittest.main()
