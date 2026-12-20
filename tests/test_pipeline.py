import contextlib
import io
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from optiscout.backends import Backend, google_signed, pick_model, serial, unpack
from optiscout.cli import main, parser
from optiscout.common import ROOT, read
from optiscout.pipeline import Pipeline
from optiscout.winutil import NamedMutex, ProcResult, run_process
from test_core import FIX, LocalCase


class BackendTests(LocalCase):
    def call(self, backend):
        return backend.call("测试", cwd=self.work, role="analyst", mode="read", timeout=3, expect_json=True)

    def test_quota(self):
        for error in ("usage limit", "HTTP 429", "RESOURCE_EXHAUSTED", "额度用完"):
            b = Backend("fake", {"script": {"analyst": [{"_error": error}, {}]}})
            result = self.call(b)
            self.assertFalse(result.ok)
            self.assertFalse(result.retryable)
            self.assertEqual(b.index["analyst"], 1)

    def test_session_error(self):
        sid = "ab12cd34"
        self.put(f".codex/sessions/2025/01/01/rollout-{sid}.jsonl",
                 '{"payload":{"type":"task_complete","error":{"message":"quota","codex_error_info":"limit"}}}')
        with patch("optiscout.backends.Path.home", return_value=self.work):
            self.assertEqual(Backend.session_error(sid), ("quota", "limit"))
            self.assertEqual(Backend.session_error("../bad"), ("", ""))

    def test_script_quota(self):
        b = Backend("codex_script", {})
        proc = ProcResult(1, "会话ID: abcdefab\n", "", False, 0)
        with patch.object(b, "_launch", return_value=proc), patch.object(b, "session_error", return_value=("usage limit", "")):
            self.assertFalse(self.call(b).retryable)

    def test_pickers(self):
        self.assertEqual(pick_model("pick:foo,bar", ["Gemini-foo", "openai/foo", "auto/foo", "google/foo",
                                                     "vertex/foo", "antigravity/foo", "valid/bar"]), "valid/bar")
        with self.assertRaises(ValueError):
            pick_model("openai/no", ["openai/no"])

    def test_envelopes(self):
        self.assertEqual(unpack("claude", '{"result":"ok"}')[0], "ok")
        self.assertEqual(unpack("antigravity", '{"response":"ok"}')[0], "ok")
        self.assertEqual(unpack("codex_script", "线路: direct\n会话ID: abc\n----- Codex 汇报 -----\nok")[:2], ("ok", "abc"))
        events = '{"thread_id":"abc"}\n{"item":{"type":"agent_message","text":"ok"}}'
        self.assertEqual(unpack("codex_exec", events)[:2], ("ok", "abc"))

    def test_signature_fields(self):
        for status, subject, ok in [("Valid", "CN=Google LLC, O=Google LLC, C=US", True),
                                    ("Invalid", "O=Google LLC", False),
                                    ("Valid", 'CN="x, O=Google LLC", O=Other', False),
                                    ("Valid", "O=Google LLC, O=Other", False)]:
            with patch("optiscout.backends.authenticode", return_value=(status, subject)):
                self.assertEqual(google_signed("agy.exe"), ok)

    def test_bad_signature_no_launch(self):
        exe = self.put("agy.exe", "placeholder")
        b = Backend("antigravity", {"exe": str(exe)})
        with patch("optiscout.backends.serial", return_value=contextlib.nullcontext()), \
                patch("optiscout.backends.google_signed", return_value=False) as check, \
                patch("optiscout.backends.run_process") as run:
            result = self.call(b)
            self.assertFalse(result.ok)
            run.assert_not_called()
            if os.name == "nt":
                check.assert_called_once()

    def test_serial_and_interval(self):
        lock, events = threading.Lock(), []
        class Mutex:
            def __init__(self, name):
                pass
            def acquire(self, seconds):
                return lock.acquire(timeout=seconds)
            def close(self):
                lock.release()
        def worker():
            with serial(self.work / "stamp", .06, 2, Mutex):
                # monotonic 在 Windows 上约 15 ms 一跳，测 60 ms 间隔会误判，改用高精度计时。
                events.append(("start", time.perf_counter()))
                time.sleep(.02)
                events.append(("end", time.perf_counter()))
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(lambda _: worker(), range(2)))
        self.assertEqual([e[0] for e in events], ["start", "end", "start", "end"])
        self.assertGreaterEqual(events[2][1] - events[1][1], .05)

    def test_windows_process_mutex(self):
        if os.name != "nt":
            self.skipTest("仅 Windows")
        name = "Local\\optiscout-test-" + str(os.getpid())
        lock = NamedMutex(name)
        try:
            self.assertTrue(lock.acquire(1))
            code = f"from optiscout.winutil import NamedMutex; m=NamedMutex({name!r}); print(m.acquire(.05));m.close()"
            result = run_process([sys.executable, "-B", "-c", code], cwd=ROOT, timeout=5)
            self.assertEqual(result.stdout.strip(), "False")
        finally:
            lock.close()


class PipelineTests(LocalCase):
    def setUp(self):
        super().setUp()
        self.run_dir = self.work / "run"
        self.argv = ["run", str(FIX / "sample_project"), "--run-dir", str(self.run_dir),
                     "--offline", "--config", str(FIX / "fake.json")]

    def invoke(self, args):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return main(args)

    def test_full_and_resume(self):
        with patch("optiscout.search.get_json", side_effect=AssertionError), \
                patch("optiscout.backends.Backend._launch", side_effect=AssertionError):
            self.assertEqual(self.invoke(self.argv), 0)
        report = (self.run_dir / "report.md").read_text("utf8")
        for value in ("C01", "C02", "G01", "GPL/AGPL", "暂不处理", "tenacity", "演示数据"):
            self.assertIn(value, report)
        self.assertLess(report.index("C02"), report.index("C01"))
        self.assertEqual(len(read(self.run_dir / "references.json")["cards"]), 4)
        for path in self.run_dir.rglob("*.json"):
            self.assertEqual(read(path)["schema_version"], 1)
        (self.run_dir / "report.md").unlink()
        with patch("optiscout.backends.Backend.call", side_effect=AssertionError):
            self.assertEqual(self.invoke(self.argv), 0)
        self.assertEqual(report, (self.run_dir / "report.md").read_text("utf8"))

    def test_stages(self):
        args = self.argv.copy()
        args[0] = "scan"
        self.assertEqual(self.invoke(args), 0)
        for stage in ("scout", "report"):
            self.assertEqual(self.invoke([stage, str(self.run_dir), "--config", str(FIX / "fake.json"),
                                          "--offline", "--only", "C01"]), 0)
        self.assertNotIn("C02", (self.run_dir / "report.md").read_text("utf8"))

    def test_scoped_rerun_and_stale_reference(self):
        self.assertEqual(self.invoke(self.argv), 0)
        options = ["--offline", "--config", str(FIX / "fake.json")]
        self.assertEqual(self.invoke(["scout", str(self.run_dir), "--only", "C02"] + options), 0)
        cards = read(self.run_dir / "references.json")["cards"]
        self.assertEqual(len(cards), 4)
        self.assertEqual(next(c for c in cards if c["id"] == "C02")["verdict"], "write_ourselves")
        self.assertEqual(self.invoke(["scan"] + self.argv[1:]), 0)
        self.assertEqual(self.invoke(["report", str(self.run_dir)] + options), 0)
        self.assertNotIn("示例命令行工具", (self.run_dir / "report.md").read_text("utf8"))

    def test_failure_checkpoint(self):
        args = parser().parse_args(self.argv)
        pipeline = Pipeline(args, self.cfg)
        with patch("optiscout.pipeline.scout", side_effect=RuntimeError("中断")):
            with self.assertRaises(RuntimeError):
                pipeline.execute()
        self.assertEqual(read(self.run_dir / "state.json")["stages"]["scout"]["status"], "failed")
        with patch("optiscout.pipeline.profile", side_effect=AssertionError):
            self.assertEqual(self.invoke(self.argv), 0)

    def test_quota_stops_stage(self):
        self.cfg["backends"]["fake"]["script"]["scout"] = [{"_error": "429"}, {}]
        pipeline = Pipeline(parser().parse_args(self.argv), self.cfg)
        with self.assertRaisesRegex(RuntimeError, "未自动重试"):
            pipeline.execute()
        self.assertEqual(pipeline.models["fake"].index["scout"], 1)
        self.assertNotIn("judge", pipeline.models["fake"].index)

    def test_offline_and_dry_no_real_backend(self):
        argv = self.argv[:4] + ["--offline", "--baseline", "--test", "unused"]
        with patch("optiscout.backends.Backend.call", side_effect=AssertionError), \
                patch("optiscout.pipeline.baseline", side_effect=AssertionError), \
                patch("optiscout.search.get_json", side_effect=AssertionError), \
                patch("optiscout.search.run_process", side_effect=AssertionError):
            self.assertEqual(self.invoke(argv), 0)
            self.assertEqual(self.invoke(["--dry-run"] + self.argv), 0)
        self.assertTrue(list((self.run_dir / "preview" / "calls").glob("*.prompt.md")))

    def test_baseline_opt_in(self):
        args = parser().parse_args([a for a in self.argv if a != "--offline"])
        with patch("optiscout.pipeline.baseline", return_value=[]) as run:
            Pipeline(args, self.cfg).scan()
            run.assert_not_called()
            args.baseline, args.test = True, "example"
            Pipeline(args, self.cfg).scan()
            run.assert_called_once()

    def test_secret_never_in_report_or_log(self):
        secret = "sk-" + "a"*35
        item = self.cfg["backends"]["fake"]["script"]["analyst"]["candidates"][0]
        item["evidence"] = secret
        item["title"] = "password=" + secret
        Pipeline(parser().parse_args(self.argv), self.cfg).execute()
        for name in ("report.md", "log.txt"):
            self.assertNotIn(secret, (self.run_dir / name).read_text("utf8"))

    def test_stubs(self):
        for name in ("improve",):
            self.assertEqual(self.invoke([name]), 0)
