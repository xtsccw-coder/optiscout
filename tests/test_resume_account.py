"""断点安全和账号提示。所有模型均由本地替身拦截。"""
from dataclasses import replace
from unittest.mock import patch

from optiscout.backends import Backend, Result
from optiscout.common import read, save
from optiscout.pipeline import run_pipeline
from test_batch2 import BatchCase


class ResumeTests(BatchCase):
    def test_saved_modes_before_baseline_and_model(self):
        self.cfg["roles"]["analyst"] = "codex_exec"
        for mode in ("dry", "saved_dry", "legacy", "offline"):
            with self.subTest(mode=mode):
                folder = self.root / mode
                opts = replace(self.options, command="scan", run_dir=str(folder),
                               dry_run=mode.endswith("dry"), offline=not mode.endswith("dry"))
                self.assertTrue(run_pipeline(opts, self.cfg)["ok"])
                if mode == "saved_dry":
                    state = read(folder / "state.json")
                    state.pop("dry")
                    save(folder / "state.json", **state)
                if mode == "legacy":
                    state = read(folder / "state.json")
                    state.pop("run_options")
                    state.pop("simulated")
                    save(folder / "state.json", **state)
                resumed = replace(opts, offline=False, dry_run=False, baseline=True, test="never")
                with patch("optiscout.pipeline.baseline", return_value=[]) as baseline, \
                        patch.object(Backend, "call", return_value=Result(True, data={"candidates": []})) as call:
                    result = run_pipeline(resumed, self.cfg)
                self.assertTrue(result["ok"], result)
                self.assertEqual((baseline.call_count, call.call_count), (0, 0))
                saved = read(folder / "state.json")["run_options"]
                self.assertTrue(saved["dry_run" if mode.endswith("dry") else "offline"])
                self.assertFalse((folder / "preview").exists())

    def test_account_errors_reach_cli_and_state(self):
        for name, detail, expected in [
            ("agy", "Eligibility check failed: Verify your account", ("Antigravity", "浏览器")),
            ("codex", "x" * 400 + "try again at Dec 23rd, 2026 8:55 AM. usage_limit_exceeded",
             ("Codex", "2026-12-23 08:55")),
        ]:
            with self.subTest(name=name):
                folder = self.root / name
                self.script["analyst"] = [{"_error": detail + " token=never_echo_this"}, {}]
                out = self.cli("scan", self.target, "--run-dir", folder, "--offline",
                               "--config", self.config_file, code=1)
                error = out["error"]
                self.assertIn("--offline", error["resume_cmd"])
                self.assertNotIn("核对配置", error["hint"])
                self.assertNotIn("never_echo_this", str(error))
                self.assertEqual(error["message"], read(folder / "state.json")["error"]["message"])
                for part in expected:
                    self.assertIn(part, error["message"])

    def test_account_error_model_and_timestamp(self):
        from datetime import datetime
        from optiscout.winutil import ProcResult
        self.cfg["roles"]["analyst"] = "codex_exec"
        self.cfg["role_options"] = {"analyst": {"model": "test-model"}}
        proc = ProcResult(1, "", '{"code":"usage_limit_exceeded","resets_at":1800000000}', False, 0)
        with patch.object(Backend, "_launch", return_value=proc) as launch:
            out = run_pipeline(replace(self.options, command="scan", offline=False), self.cfg)
        launch.assert_called_once()
        self.assertIn("test-model", out["error"]["message"])
        self.assertIn(datetime.fromtimestamp(1800000000).strftime("%Y-%m-%d %H:%M"), out["error"]["message"])
        self.assertIn("--run-dir", out["error"]["resume_cmd"])
