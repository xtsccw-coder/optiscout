import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from optiscout.backends import Backend
from optiscout.common import config, validate_improve_roles, resolve_role
from optiscout.privacy import Sanitizer, sensitive
from optiscout.scan import excerpts
from test_core import LocalCase


class ModelHandler(BaseHTTPRequestHandler):
    protocol = "openai"
    seen = []
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.__class__.seen.append((self.path, body, dict(self.headers)))
        if self.path.endswith("/chat/completions"):
            payload = {"choices": [{"message": {"content": "{\"ok\":true}"}, "finish_reason": "stop"}]}
        elif self.path.endswith("/messages"):
            payload = {"content": [{"type": "text", "text": "{\"ok\":true}"}], "stop_reason": "end_turn"}
        else:
            payload = {"candidates": [{"content": {"parts": [{"text": "{\"ok\":true}"}]},
                                       "finishReason": "STOP"}]}
        data = json.dumps(payload).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
    def log_message(self, *args): pass


class V02EngineTests(LocalCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), ModelHandler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown(); cls.server.server_close()
    def api(self, name):
        base = f"http://127.0.0.1:{self.server.server_port}/v1"
        return Backend(name, {"base_url": base, "model": "local-test", "api_key": "local-key"})
    def test_three_http_protocols_and_secret_is_not_logged(self):
        for name in ("openai_compat", "anthropic_api", "gemini_api"):
            b = self.api(name)
            result = b.call("token=sk_live_abcdefghijklmnop", cwd=self.work, role="analyst",
                            mode="read", timeout=5, expect_json=True)
            self.assertTrue(result.ok, (name, result.error))
            self.assertEqual(result.data, {"ok": True})
            for path in (self.work / "calls").iterdir():
                text = path.read_text("utf8")
                self.assertNotIn("local-key", text)
                self.assertNotIn("sk_live_abcdefghijklmnop", text)
        self.assertEqual(len(ModelHandler.seen), 3)
        for _, body, headers in ModelHandler.seen[-3:]:
            self.assertNotIn("local-key", json.dumps(body))
            self.assertIn("local-key", json.dumps(headers))
    def test_query_blacklist_keeps_ordinary_technical_terms(self):
        s = Sanitizer("sample", self.cfg)
        for q in ("ffmpeg", "webview2", "sqlite wal", "rust egui", "pytorch kv cache", "go sync.pool"):
            self.assertEqual(s.clean(q)[0], q)
        for secret in ("hf_abcdefghijklmnopqrstuvwxyz123456", "ya29.abcdefghijklmnopqrstuv",
                       "sk_live_abcdefghijklmnopqrstu", "https://hooks.slack.com/services/a/b/c"):
            self.assertTrue(sensitive(secret)); self.assertEqual(s.clean(secret)[0], "")
    def test_one_backend_improve_policy(self):
        cfg = config(Path(__file__).resolve().parents[1] / "config.default.json")
        cfg["roles"].update(executor="codex_exec", reviewer="codex_exec")
        self.assertEqual(validate_improve_roles(cfg), "same_family_independent")
        cfg["review_policy"] = "cross_family"
        with self.assertRaises(ValueError): validate_improve_roles(cfg)
    def test_entry_excerpt_has_core_code_and_test_budget(self):
        source = {
            "main.py": "def entry():\n    return 1\n" + ("#x\n" * 1000),
            "core.py": "class Core:\n    def run(self):\n        return 2\n" + ("#x\n" * 1000),
            "tests/test_core.py": "def test_x():\n    return 3\n" + ("#x\n" * 1000),
        }
        out = excerpts(source, 9000, entries=["main.py"])
        self.assertIn("def entry", out["main.py"])
        self.assertIn("class Core", out["core.py"])
        self.assertLess(sum(len(v) for k,v in out.items() if k.startswith("tests/")), 1300)
