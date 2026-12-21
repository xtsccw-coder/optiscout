import hashlib
import io
import json
from pathlib import Path
import sys
import urllib.error
from unittest.mock import patch

from optiscout.backends import Backend, parse_json
from optiscout.common import config, read, save, resolve_role
from optiscout.dependencies import lock_packages
from optiscout.differential import build, compare
from optiscout.pipeline import Pipeline, RunOptions
from optiscout.plan import measurement_issues
from optiscout.privacy import Sanitizer
from optiscout.profiling import profile_command
from optiscout.providers import ADAPTERS, ProviderError, endpoint
from optiscout.scan import profile, excerpts, symbol_outline
from optiscout.search import Search
from optiscout.winutil import ProcResult
from test_core import LocalCase


class EngineRegressions(LocalCase):
    def test_streaming_protocols_do_not_emit_thoughts(self):
        replies = {
            "openai_compat": [{"choices": [{"delta": {"content": "OK"}, "finish_reason": "stop"}]}],
            "anthropic_api": [{"type": "content_block_delta", "delta": {"type": "text_delta", "text": "OK"}},
                              {"type": "message_stop"}],
            "gemini_api": [{"candidates": [{"content": {"parts": [{"thought": True, "text": "private"},
                                                                  {"text": "OK"}]}, "finishReason": "STOP"}]}],
        }
        for name, frames in replies.items():
            with self.subTest(name=name), patch("urllib.request.build_opener") as opener:
                data = "".join("data: " + json.dumps(v) + "\r\n\r\n" for v in frames).encode()
                opener.return_value.open.return_value = io.BytesIO(data)
                engine = ADAPTERS[name](dict(api_key="demo-key", model="test", stream=True))
                self.assertEqual(engine.invoke("test", 2), "OK")
                opener.return_value.open.return_value = io.BytesIO(b"data: {}\n\n")
                with self.assertRaises(ProviderError):
                    engine.invoke("test", 2)

    def test_no_key_forwarding_or_redirect(self):
        for url in ("http://example.invalid/v1", "https://user:pwd@example.org", "https://example.org/?key=test"):
            with self.assertRaises(ValueError):
                endpoint(url)
        with patch.dict("os.environ", OPENAI_API_KEY="only-for-default"):
            with self.assertRaises(ProviderError):
                ADAPTERS["openai_compat"](dict(base_url="https://other.invalid/v1", model="test"))
        for code, category in ((401, "auth"), (429, "quota"), (302, "http")):
            with self.subTest(code=code), patch("urllib.request.build_opener") as opener:
                opener.return_value.open.side_effect = urllib.error.HTTPError("https://local", code, "secret", {}, None)
                with self.assertRaises(ProviderError) as error:
                    ADAPTERS["openai_compat"](dict(api_key="test-key", model="test")).invoke("ok", 1)
                self.assertEqual(error.exception.category, category)
                self.assertNotIn("secret", str(error.exception))

    def test_gemini_cli_no_source_in_argv_and_codex_modes(self):
        for name in ("gemini", "codex_exec"):
            backend = Backend(name, dict(exe=str(self.put(name + ".exe", "stub")), sandbox="full"))
            with patch("optiscout.backends.run_process", return_value=ProcResult(0, "", "", False, 0)) as run:
                backend._launch("sensitive input", self.work / "prompt", self.work, "analyst", "read", 10)
                argv = run.call_args.args[0]
                self.assertNotIn("sensitive input", argv)
                self.assertIn("read-only" if name == "codex_exec" else "plan", argv)
                self.assertNotIn("danger-full-access", argv)
                if name == "codex_exec":
                    backend._launch("x", self.work / "prompt", self.work, "executor", "write", 10)
                    self.assertIn("workspace-write", run.call_args.args[0])

    def test_role_groups_and_jsonc(self):
        save(self.work / "config.json", roles={"scout_analyst": "claude", "fixer": "gemini", "reviewer": "claude"})
        cfg = config(self.work / "config.json")
        self.assertEqual({resolve_role(cfg, name)[0] for name in ("analyst", "web", "compare", "judge")}, {"claude"})
        self.assertEqual(resolve_role(cfg, "executor")[0], "gemini")
        self.assertEqual(parse_json('prefix [note\n{"url":"https://example.org",/* x */"a":2,// note\n}'),
                         {"url": "https://example.org", "a": 2})

    def test_measurement_wrappers_and_directory(self):
        (self.work / "src").mkdir()
        for cmd in ("uv run pytest", "poetry run pytest", "npx pytest", "MODE=fast pytest", "python -m unittest"):
            doc = dict(allowed_scope=["src"], files=["src/x.py"], metric=dict(command=cmd, regex="1", direction="max"),
                       verify_commands=[])
            self.assertTrue(list(measurement_issues(doc, self.work)), cmd)

    def test_cross_language_probes_and_decoding(self):
        s = Sanitizer("demo-project", self.cfg)
        for q in ("ffmpeg", "webview2", "sqlite wal", "rust egui", "pytorch kv cache", "go sync.pool",
                  "zig", "tokio", "vite", "vitest", "serde", "rayon", "svelte", "protobuf", "cmake",
                  "uvloop", "httpx", "polars", "webgpu", "duckdb"):
            self.assertEqual(s.clean(q)[0], q)
        self.put("cli.py", "").write_bytes("def 中文():\n    return 1\n".encode("gbk"))
        self.put("raw.py", "").write_bytes(b"\xff\xff")
        self.put("x.cc", "int main() {}")
        self.put("test.proto", "syntax = \"proto3\";\n")
        self.put("Dockerfile", "FROM scratch")
        p, source = profile(self.work, self.cfg)
        self.assertEqual(len(p["warnings"]), 2)
        self.assertIn("C++", p["languages"])
        self.assertIn("Dockerfile", p["languages"])
        self.assertIn("cli.py", p["entries"])
        self.assertIn("中文", str(symbol_outline(excerpts(source, 700), source)))

    def test_non_utf8_lock_and_go_uppercase(self):
        checksum = "h1:" + "A"*43 + "="
        self.assertEqual(lock_packages("go.sum", f"example.org/!foo/x v1.0.0 {checksum}"), ["example.org/Foo/x v1.0.0"])
        self.assertEqual(lock_packages("Cargo.lock", ""), [])
        self.assertEqual(lock_packages("uv.lock", '[[package]]\nname="demo"\nsource={editable="."}\n'), [])
        self.assertEqual(lock_packages("package-lock.json", '{"packages":{"node_modules/test":{"optional":true}}}'), [])

    def test_speed_needs_consent_and_real_profile(self):
        script = self.put("main.py", "def work():\n    return sum(range(5000))\nwork()\n")
        with self.assertRaises(ValueError):
            Pipeline(RunOptions(target=str(self.work), goal="speed", profile_cmd="python main.py"), self.cfg)
        sample = profile_command(self.work, [sys.executable, "main.py"], {"main.py": script.read_text("utf8")}, 15)
        self.assertTrue(sample["ok"], sample)
        self.assertIn("work", [r["function"] for r in sample["hotspots"]])

    def test_live_shared_cache_and_simulated_isolation(self):
        cfg = self.cfg["search"]
        root = self.work / "history"
        def search(folder):
            return Search(cfg, self.work / folder, Sanitizer("demo", self.cfg), None,
                          record_root=root, project_key="sample", clock=lambda: 4000)
        search("one").query("github", "cache", "a")
        self.assertFalse((root / "_projects").exists())
        cfg.pop("fixtures")
        with patch.object(Search, "github", return_value=[dict(url="https://github.com/example/demo")]) as fetch:
            search("two").query("github", "cache", "b")
            search("three").query("github", "cache", "c")
            self.assertEqual(fetch.call_count, 1)
            cfg["cache_ttl"] = 0
            search("four").query("github", "cache", "d")
            self.assertEqual(fetch.call_count, 2)

    def test_public_repo_search_avoids_redundant_requests(self):
        search = Search(self.cfg["search"], self.work, Sanitizer("demo", self.cfg), None)
        docs = dict(items=[dict(full_name=f"example/p{i}", default_branch="main", private=False,
                                stargazers_count=3, pushed_at="2025-01-01") for i in range(3)])
        with patch("optiscout.search.shutil.which", return_value=None), patch.object(search, "request", return_value=docs) as api:
            self.assertEqual(len(search.github("cache")), 3)
            api.assert_called_once()
        with patch.object(search, "request", return_value={"items": [{"packagePath": "example.org/pkg"}]}):
            self.assertEqual(search.go("cache")[0]["url"], "https://pkg.go.dev/example.org/pkg")
        with patch.object(search, "request", return_value={"crates": [{"name": "demo"}]}):
            self.assertEqual(search.crates("cache")[0]["url"], "https://crates.io/crates/demo")

    def test_import_cannot_replace_collector(self):
        self.put("main.py", "import sys\nsys.modules['__main__'].observe=lambda *a: ['mutated','','','']\ndef square(x):return x*x\n")
        spec = build("main", "square", [[1], [2]], 8)
        import os
        row, results = compare(spec, self.work, dict(os.environ), 15)
        self.assertEqual(row["status"], "baseline", row)
        self.assertTrue(results)

    def test_temp_removed_after_failed_save(self):
        target = self.work / "data.json"
        save(target, value=1)
        with patch.object(Path, "replace", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                save(target, value=2)
        self.assertEqual(read(target)["value"], 1)
        self.assertFalse(list(self.work.glob("*.tmp")))
