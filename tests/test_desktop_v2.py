import http.client
import json
import shutil
import threading
from pathlib import Path
from unittest.mock import patch

from optiscout.common import read
from optiscout.desktop_api import DesktopApi, new_token
from optiscout.webui import PanelServer
from optiscout.worktree import git
from test_core import FIX, LocalCase


class DesktopV2(LocalCase):
    def setUp(self):
        super().setUp()
        self.target = self.work / "示例 & 项目"
        shutil.copytree(FIX / "sample_project", self.target)
        self.file = self.target / "main.py"
        self.initial = self.file.read_bytes()
        self.cfg.update(record_root=str(self.work / "history"), desktop_edits=True)
        self.api = DesktopApi(self.cfg, config_path=self.work / "config.local.json")
        self.addCleanup(self.api.close)

    def post(self, route, **data):
        return self.api.dispatch("POST", "/api/v2/" + route, data, self.api.token)

    def finish(self, info):
        job = self.api.jobs[info["job_id"]]
        self.assertTrue(job.finished.wait(60))
        self.assertEqual(job.status, "done", job.message)
        return info

    def prepare(self):
        job = self.finish(self.post("jobs/analyze", target=str(self.target), allow_network=False))
        card = self.post("fixes/prepare", run_id=job["run_id"], candidate_id="C02")
        ids = dict(run_id=job["run_id"], plan_id=card["plan_id"])
        with self.assertRaises(PermissionError):
            self.post("fixes/run", **ids, confirm_token="wrong")
        self.assertEqual(self.file.read_bytes(), self.initial)
        self.finish(self.post("fixes/run", **ids, confirm_token=card["confirm_token"]))
        with self.assertRaises(PermissionError):
            self.post("fixes/run", **ids, confirm_token=card["confirm_token"])
        result = self.api.dispatch("GET", "/api/v2/fixes/{run_id}/{plan_id}/result".format(**ids),
                                   {}, self.api.token)
        self.assertEqual(result["status"], "ready_to_apply")
        self.assertIn("result = list()", result["diffs"][0]["diff"])
        self.assertEqual(result["review"]["verdict"], "pass")
        self.assertEqual(self.file.read_bytes(), self.initial)
        return ids, result

    def test_non_git_and_rollback(self):
        self.assertTrue(self.post("providers/test", name="fake")["ok"])
        ids, result = self.prepare()
        applied = self.post("fixes/apply", **ids, apply_token=result["apply_token"])
        self.assertIn(b"result = list()", self.file.read_bytes())
        self.post("fixes/rollback", **ids, rollback_token=applied["rollback_token"])
        self.assertEqual(self.initial, self.file.read_bytes())

    def test_git_apply_cleanup(self):
        git(self.target, "init", "-q", "-b", "main")
        git(self.target, "add", ".")
        git(self.target, "-c", "user.name=test", "-c", "user.email=test@localhost", "commit", "-qm", "test")
        ids, result = self.prepare()
        applied = self.post("fixes/apply", **ids, apply_token=result["apply_token"])
        self.assertIn(b"result = list()", self.file.read_bytes())
        self.assertTrue(applied["worktree_cleaned"])
        self.assertEqual(git(self.target, "worktree", "list", "--porcelain").count("worktree "), 1)

    def test_drift_refuses_to_overwrite(self):
        ids, result = self.prepare()
        self.file.write_text("edited by user", encoding="utf8")
        with self.assertRaises(ValueError):
            self.post("fixes/apply", **ids, apply_token=result["apply_token"])
        self.assertEqual(self.file.read_text("utf8"), "edited by user")

    def test_cancel_and_replay(self):
        payload = dict(target=str(self.target), allow_network=True)
        prompt = self.post("jobs/analyze", **payload)
        self.assertEqual(prompt["status"], "needs_confirmation")
        self.assertFalse(self.api.jobs)
        with self.assertRaises(PermissionError):
            self.post("jobs/analyze", **payload, goal="libs", confirm_token=prompt["confirm_token"])
        info = self.post("jobs/analyze", target=str(self.target))
        status = self.post("jobs/" + info["job_id"] + "/cancel")
        self.assertEqual(status["status"], "cancelled")
        self.assertEqual(read(Path(info["run_dir"]) / "state.json")["status"], "cancelled")

    def test_http_isolation(self):
        token = new_token()
        for enabled in (None, token):
            with PanelServer(("127.0.0.1", 0), self.cfg, desktop_token=enabled) as server:
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    for value, origin, status in (("", "", 403), (token, "https://other.invalid", 403),
                                                  (token, "", 200 if enabled else 403)):
                        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
                        headers = {"Content-Type": "application/json", "X-Optiscout-Session": value}
                        if origin:
                            headers["Origin"] = origin
                        conn.request("POST", "/api/v2/providers/test", b'{"name":"fake"}', headers)
                        resp = conn.getresponse()
                        self.assertEqual(resp.status, status, resp.read())
                        conn.close()
                finally:
                    server.shutdown()
                    thread.join()

    def test_save_key_never_exposed(self):
        with patch("pathlib.Path.home", return_value=self.work), patch("optiscout.desktop_api.detect_environment", return_value={}):
            key = "unit-only-credential"
            reply = self.post("providers/save", name="openai_compat",
                              settings={"model": "demo", "api_key": key, "base_url": "http://127.0.0.1:8080/v1"},
                              roles={"scout_analyst": "openai_compat"})
            self.assertNotIn(key, json.dumps(reply))
            self.assertNotIn(key, self.api.config_path.read_text("utf8"))
            self.assertEqual(reply["roles"]["scout_analyst"], "openai_compat")
