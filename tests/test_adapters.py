import contextlib
import io
import os
import urllib.error
from unittest.mock import patch

from optiscout.backends import Backend, parse_json, unpack
from optiscout.common import ROOT, read
from optiscout.privacy import Sanitizer
from optiscout.search import Search, fetch_json
from optiscout.winutil import ProcResult
from test_core import LocalCase


def proc(text="", code=0, err="", timeout=False):
    return ProcResult(code, text, err, timeout, 0)


class AdapterReview(LocalCase):
    def ask(self, b):
        return b.call("测试", cwd=self.work, role="analyst", mode="read", timeout=5, expect_json=True)

    def test_codex_modes(self):
        defaults = read(ROOT / "config.default.json")
        self.assertEqual(defaults["backends"]["codex_exec"]["sandbox"], "danger-full-access")
        self.assertEqual(defaults["backends"]["codex_script"]["sandbox"], "full")
        self.assertEqual(defaults["backends"]["codex_script"]["via"], "direct")
        for short, long in (("full", "danger-full-access"), ("read", "read-only"), ("write", "workspace-write")):
            for value in (short, long):
                for name in ("codex_exec", "codex_script"):
                    b = Backend(name, dict(sandbox=value, task_script="example.ps1"))
                    with patch("optiscout.backends.find_codex", return_value="codex"), \
                            patch("optiscout.backends.run_process", return_value=proc()) as run:
                        b._launch("prompt", self.work / "input.md", self.work, "analyst", "read", 8)
                    cmd = run.call_args.args[0]
                    script = name == "codex_script"
                    self.assertEqual(cmd[cmd.index("-Mode" if script else "--sandbox")+1], short if script else long)
                    self.assertEqual(run.call_args.kwargs["timeout"], 128 if script else 8)

    def test_codex_auto(self):
        with patch("optiscout.winutil.shutil.which", return_value="auto-found") as which:
            for exe in ("auto", "", str(self.work / "gone.exe")):
                self.assertEqual(Backend("codex_exec", {"exe": exe}).exe, "auto-found")
            which.assert_called_with("codex")
        if os.name == "nt":
            for version in ("1.9", "1.10"):
                self.put(f"WindowsApps/OpenAI.Codex_{version}_x/app/resources/codex.exe", "stub")
            # Windows 上 patch.dict 清空再恢复环境会丢失空值（如 Git 的命令行配置）。
            with patch("os.environ", dict(os.environ, PROGRAMFILES=str(self.work), ProgramFiles=str(self.work))), \
                    patch("optiscout.winutil.shutil.which", return_value=None):
                self.assertIn("1.10", Backend("codex_script", {}).exe)

    def test_ag_real_args_mocked_process(self):
        if os.name != "nt":
            self.skipTest("仅 Windows 支持签名检查")
        b = Backend("antigravity", dict(exe=str(self.put("agy.exe", "stub")), stamp_file=str(self.work / "stamp"),
                                         model="fake-model", min_interval_sec=10, mutex_name="test"))
        file = self.put("input.md", "test")
        with patch("os.environ", dict(os.environ, HTTP_PROXY="system-http", HTTPS_PROXY="system-https",
                                      NO_PROXY="localhost")), \
                patch("optiscout.backends.google_signed", return_value=True), \
                patch("optiscout.backends.serial", return_value=contextlib.nullcontext()) as serial, \
                patch("optiscout.backends.run_process", return_value=proc()) as launch:
            b._launch("x", file, self.work / "sub", "judge", "read", 8)
        serial.assert_called_once_with(self.work / "stamp", 10, 8, mutex_name="test")
        cmd, env = launch.call_args.args[0], launch.call_args.kwargs["env"]
        self.assertIn("--dangerously-skip-permissions", cmd)
        self.assertEqual(cmd[cmd.index("--add-dir")+1], str(file.parent))
        self.assertEqual(env["HTTP_PROXY"], "system-http")
        self.assertEqual(env["HTTPS_PROXY"], "system-https")
        self.assertEqual(env["NO_PROXY"], "localhost")

    def test_gateway(self):
        cfg = dict(via="local", gateway_default_url="http://example.org:1234",
                   gateway_launcher=str(self.put("launcher.lnk", "stub")))
        b = Backend("codex_script", cfg)
        with patch("optiscout.backends.listening", side_effect=[False, True]) as ports, \
                patch("optiscout.backends.launch_gateway") as launch, patch("optiscout.backends.time.sleep"):
            with self.assertRaises(ValueError):
                b.ensure_gateway(start=True)
            ports.assert_not_called()
            cfg["gateway_default_url"] = "http://127.0.0.1:1234"
            self.assertIn("已启动", b.ensure_gateway(start=True))
            launch.assert_called_once()

    def test_web_permissions(self):
        with patch("optiscout.backends.find_codex", return_value="codex"), \
                patch("optiscout.backends.run_process", return_value=proc()) as run:
            with self.assertRaisesRegex(ValueError, "不支持网页"):
                Backend("codex_script", {})._launch("x", self.work / "p", self.work, "web", "web", 1)
            Backend("claude", {"exe": str(self.put("cli.exe", "stub"))})._launch(
                "x", self.work / "p", self.work, "web", "web", 1)
            cmd = run.call_args.args[0]
            self.assertIn("--dangerously-skip-permissions", cmd)
            self.assertEqual(cmd[cmd.index("--allowedTools")+1], "WebSearch")

    def test_json_extraction(self):
        for tag in ("json", "JSON", "jsonc", ""):
            self.assertEqual(parse_json('解释\n```' + tag + '\n{"x":[1,],}\n```\n完'), {"x": [1]})
        self.assertEqual(parse_json('before {"x":"},", "sub":{"y":2}} after')["x"], "},")
        for invalid in ('{"x":{"y":1}', 'bad [ {"x":2} ]', '```json\n{"ok":1}\n```\n```JSON\n{"bad":1}'):
            with self.assertRaisesRegex(ValueError, "响应不含有效 JSON 对象"):
                parse_json(invalid)

    def test_repair_once(self):
        b = Backend("claude", {})
        with patch.object(b, "_launch", side_effect=[proc('{"result":"bad"}'), proc('{"result":"{}"}')]) as run:
            self.assertTrue(self.ask(b).ok)
            self.assertIn("修复", run.call_args.args[0])
            self.assertEqual(run.call_count, 2)
        with patch.object(b, "_launch", return_value=proc('{"result":"bad"}')) as run:
            self.assertIn("JSON 格式错误", self.ask(b).error)
            self.assertEqual(run.call_count, 2)
        with patch.object(b, "_launch", return_value=proc('{"result":"usage_limit_exceeded"}')) as run:
            result = self.ask(b)
            self.assertFalse(result.retryable)
            self.assertIn("额度", result.error)
            run.assert_called_once()

    def test_envelope_and_failures(self):
        events = '{"item":null}\n{"type":"error","message":"failed"}'
        self.assertEqual(unpack("codex_exec", events)[-1], "failed")
        self.assertEqual(unpack("claude", 'text {"result":"ok"} after')[0], "ok")
        for name in ("claude", "antigravity"):
            b = Backend(name, {})
            with patch.object(b, "_launch", return_value=proc("", 7, "network down")):
                result = self.ask(b)
                self.assertTrue(result.retryable)
                self.assertIn("network down", result.error)
                self.assertIn("退出码 7", result.error)
            with patch.object(b, "_launch", return_value=proc(timeout=True)) as run:
                result = self.ask(b)
                self.assertEqual(result.error, "调用超时（5s）")
                self.assertTrue(result.retryable)
                run.assert_called_once()
            with patch.object(b, "_launch", side_effect=ValueError("签名失败")):
                self.assertIn("签名失败", self.ask(b).error)

    def test_magpie_body(self):
        b = Backend("magpie", {"base_url": "http://127.0.0.1:1000"})
        with patch("optiscout.backends.urllib.request.build_opener") as opener:
            opener.return_value.open.side_effect = urllib.error.HTTPError(
                "local", 403, "denied", {}, io.BytesIO(b'{"error":"rate_limit_exceeded"}'))
            result = self.ask(b)
        self.assertFalse(result.retryable)
        self.assertIn("额度", result.error)
        self.assertIn("403", result.error)


class ProviderReview(LocalCase):
    def setUp(self):
        super().setUp()
        cfg = self.cfg["search"]
        cfg.pop("fixtures")
        self.s = Search(cfg, self.work, Sanitizer("sample", self.cfg), None)
        self.s.pace = lambda provider: None

    def test_ref_rate_blocked(self):
        with patch("optiscout.search.shutil.which", return_value=None), \
                patch("optiscout.search.get_json", side_effect=[
                    {"items": [{"full_name": "example/repo"}]}, {"default_branch": "main"},
                    urllib.error.HTTPError("local", 429, "", {"Retry-After": "8"}, None)]) as request:
            self.s.query("github", "python", "test")
            self.s.query("github", "rust", "test")
            self.assertIn("github", self.s.blocked)
            self.assertEqual(self.s.last_headers["github"]["retry-after"], "8")
            self.assertEqual(request.call_count, 3)

    def test_404_and_branch(self):
        with patch("optiscout.search.shutil.which", return_value=None), \
                patch("optiscout.search.get_json", side_effect=[
                    {"items": [{"full_name": "example/gone"}, {"full_name": "example/ok"}]},
                    urllib.error.HTTPError("local", 404, "", {}, None),
                    {"default_branch": "release/v1", "id": 42}, {"object": {"sha": "a"*40}}]) as request:
            hit = self.s.query("github", "python", "test")[0]
            self.assertEqual(hit["repo_id"], 42)
            self.assertTrue(request.call_args.args[0].endswith("heads/release/v1"))

    def test_headers_and_304(self):
        with patch("optiscout.search.urllib.request.build_opener") as opener:
            mock = opener.return_value.open
            response = mock.return_value.__enter__.return_value
            response.status = 200
            response.headers = {"ETag": "abc", "X-RateLimit-Remaining": "9", "X-RateLimit-Reset": "10", "other": "no"}
            response.read.return_value = b'{"info":{"name":"zope.interface"},"urls":[{"upload_time_iso_8601":null}]}'
            result = self.s.query("pypi", "zope.interface", "C01")
            self.assertIsNone(result[0]["last_update"])
            data = read(next((self.work / "search_cache").glob("*.json")))
            self.assertEqual(data["headers"], self.s.last_headers["pypi"])
            self.assertEqual(data["headers"]["etag"], "abc")
            self.assertNotIn("other", data["headers"])
            mock.side_effect = urllib.error.HTTPError("local", 304, "", {"ETag": "abc"}, None)
            self.assertEqual(fetch_json("https://example.org", 1, "abc"), (None, {"etag": "abc"}, 304))
            self.assertIn(("If-none-match", "abc"), mock.call_args.args[0].header_items())

    def test_npm_missing(self):
        with patch("optiscout.search.get_json", return_value={"objects": [
                {"package": {"links": None}}, {"package": {"name": "x"}},
                {"package": {"name": "demo", "links": {"npm": "https://example.org/pkg"}}}]}):
            self.assertEqual(self.s.query("npm", "python", "test")[0]["name"], "demo")
