import copy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from optiscout.common import ROOT, config, read, save, validate_improve_roles
from optiscout.scan import git
from optiscout.winutil import run_process
from optiscout.privacy import Sanitizer, redact, valid_url
from optiscout.scan import baseline, profile, verify
from optiscout.scout import card
from optiscout.search import Search

FIX = ROOT / "tests" / "fixtures"


class LocalCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix=".test-")
        self.addCleanup(directory.cleanup)
        # Windows 的 TEMP 可能含 8.3 短名。与程序入口一样使用实际目录，
        # 避免把同一位置的长、短路径误判为越界或工作目录发生了改变。
        self.work = Path(directory.name).resolve()
        self.cfg = config(FIX / "fake.json")

    def put(self, rel, text):
        file = self.work / rel
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, "utf8")
        return file


class ScanTests(LocalCase):
    def test_manifests(self):
        self.put("requirements-dev.txt", "# note\nrequests>=2 # x\n")
        self.put("pyproject.toml", '[project]\ndependencies=["click"]\n[project.optional-dependencies]\ntest=["pytest"]\n'
                 '[project.scripts]\napp="app:main"\n[tool.poetry.dependencies]\nrich="*"\n')
        self.put("package.json", '{"dependencies":{"react":"18"},"devDependencies":{"vite":"*"},'
                 '"contributes":{},"scripts":{"test":"ignored"}}')
        self.put("Cargo.toml", '[dependencies]\nserde="1"\n[workspace.dependencies]\ntokio="*"\n')
        self.put("go.mod", "module demo\nrequire example.org/a v1\nrequire (\n example.org/b v2 // indirect\n)\n")
        self.put("main.py", "print(1)\n")
        p, _ = profile(self.work, self.cfg)
        specs = " ".join(d["spec"] for d in p["dependencies"])
        for name in ("requests", "click", "pytest", "rich", "react", "vite", "serde", "tokio",
                     "example.org/a", "example.org/b"):
            self.assertIn(name, specs)
        self.assertEqual(p["languages"]["Python"], dict(files=1, lines=1))
        self.assertIn("VS Code", p["plugins"])
        self.assertIn("npm test", p["tests"])
        self.assertIn("main.py", p["entries"])

    def test_nested_license_is_not_project_license(self):
        self.put("example/pyproject.toml", '[project]\nlicense="MIT"\n')
        self.put("nested/package.json", '{"license":"BSD-2-Clause"}')
        self.put("nested/Cargo.toml", '[package]\nlicense="GPL-3.0"\n')
        self.assertIsNone(profile(self.work, self.cfg)[0]["license"])
        self.put("package.json", '{"license":"Apache-2.0"}')
        self.assertEqual(profile(self.work, self.cfg)[0]["license"], "Apache-2.0")

    def test_plugins_and_bad_manifest(self):
        self.put("browser/manifest.json", '{"manifest_version":3}')
        self.put("notes/manifest.json", '{"id":"x","minAppVersion":"1"}')
        self.put(".claude-plugin/plugin.json", "{}")
        self.put("bad/package.json", "[]")
        p, _ = profile(self.work, self.cfg)
        self.assertEqual(set(p["plugins"]), {"Chrome", "Obsidian", "Claude Code"})
        self.assertTrue(p["warnings"])

    def test_ignore(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.work = Path(directory.name).resolve()
        self.assertEqual(run_process(["git", "init", "-q"], cwd=self.work, timeout=10).returncode, 0)
        self.cfg["max_file_bytes"] = 100
        self.put(".gitignore", "*.skip\nnested/tmp/\n")
        for d in ("node_modules", ".venv", "dist", "build", "env", "nested/tmp"):
            self.put(d + "/x.py", "no")
        self.put("big.py", "x"*101)
        self.put("config.local.json", "{}")
        self.put("omit.skip", "no")
        self.put(".env", "no")
        self.put("ok.py", "yes")
        self.put("a.bin", "\0")
        with patch("optiscout.scan.git", wraps=git) as calls:
            _, source = profile(self.work, self.cfg)
        self.assertTrue(any(c.args[1:] == ("check-ignore", "--no-index", "-z", "--stdin")
                            for c in calls.call_args_list))
        self.assertEqual(set(source), {"ok.py", ".gitignore"})

    def test_fallback_without_git(self):
        self.put("src/.gitignore", "x.py\n")
        self.put("src/x.py", "no")
        self.put("ok.py", "ok")
        with patch("optiscout.scan.shutil.which", return_value=None):
            p, source = profile(self.work, self.cfg)
        self.assertNotIn("src/x.py", source)
        self.assertIsNone(p["git"]["dirty"])

    def test_evidence(self):
        item = self.cfg["backends"]["fake"]["script"]["analyst"]["candidates"][0]
        source = {"main.py": "\n"*9 + item["evidence"]}
        self.assertEqual(verify(item, source)["status"], "verified")
        for change in [dict(locations=["missing.py:1"]), dict(locations=["main.py:11"]),
                       dict(locations=["main.py:0"]), dict(evidence="invented"), dict(category="other"),
                       dict(evidence=""), dict(locations=[])]:
            with self.subTest(change=change):
                self.assertEqual(verify({**item, **change}, source)["status"], "unverified")
        measurement = {"kind": "test", "seconds": 2}
        self.assertEqual(verify(dict(item, evidence=measurement), source, [measurement])["status"], "verified")

    def test_baseline_exit_and_timeout(self):
        rows = baseline(self.work, {"test": [sys.executable, "-B", "-c", "raise SystemExit(3)"],
                                     "bench": [sys.executable, "-B", "-c", "import time;time.sleep(5)"], "timeout": 1})
        self.assertEqual(rows[0]["exit_code"], 3)
        self.assertTrue(rows[1]["timed_out"])


class PrivacyTests(LocalCase):
    def setUp(self):
        super().setUp()
        self.cfg["private_terms"] = ["redis", "hidden-company"]
        with patch("optiscout.privacy.getpass.getuser", return_value="rust"), \
                patch("optiscout.privacy.socket.gethostname", return_value="docker"):
            self.s = Sanitizer("cli", self.cfg, ["git@github.com:cache/retry.git"])

    def test_private(self):
        q = r"python C:\Users\dev\private /home/dev/x ../secret.txt foo@bar.net 127.0.0.1 ::1 "
        q += "https://example.org/foo?bar=z corp.local @username rust docker cli redis cache retry hidden-company"
        self.assertEqual(self.s.clean(q)[0], "python")
        self.assertEqual(self.s.clean("unknownword")[0], "")
        self.assertEqual(self.s.clean("PYTHON LRU")[0], "python lru")

    def test_secret(self):
        for value in ("sk-" + "x"*30, "ghp_"+"z"*30, "api_key=demo", "token: abc12345",
                      "Bearer " + "a"*40, "password='pass'", "https://a:b@foo.com"):
            self.assertEqual(self.s.clean("python " + value)[0], "")
            self.assertNotIn(value, redact(value))

    def test_multiline_redaction(self):
        key = "-----BEGIN PRIVATE KEY-----\nnot-a-real-key\n-----END PRIVATE KEY-----\npublic"
        self.assertNotIn("not-a-real-key", redact(key))
        self.assertTrue(redact(key).endswith("public"))

    def test_url_format(self):
        for url in ("file:///tmp/a", "javascript:alert(1)", "http://localhost", "https://u:p@example.org",
                    "http://10.0.0.1", "https://example.org/ bad", "https://[bad", "http://a.co:99999"):
            self.assertFalse(valid_url(url))
        self.assertTrue(valid_url("https://example.org/a?q=1"))

    def test_all_providers(self):
        cfg = copy.deepcopy(self.cfg["search"])
        cfg.pop("fixtures")
        s = Search(cfg, self.work, self.s, None)
        for provider in s.providers:
            sent = []
            s.providers[provider] = lambda query: sent.append(query) or []
            s.query(provider, "python rust redis user@example.org", "x")
            s.query(provider, "token=a", "x")
            self.assertEqual(sent, [] if provider == "pypi" else ["python"])
        self.assertTrue(all(entry["reasons"] for entry in s.queries))

    def test_web_validation_and_cache(self):
        calls = []
        def model(role, payload):
            calls.append((role, payload))
            return dict(results=[dict(title="OK", url="https://example.org", summary="一行"),
                                 dict(title="no", url="file:///x", summary="no")])
        s = Search(self.cfg["search"], self.work, self.s, model)
        self.assertEqual(len(s.query("web", "python rust", "x")), 1)
        self.assertEqual(len(s.query("web", "python", "y")), 1)
        self.assertEqual(calls, [("web", {"query": "python"})])

    def test_url_provenance(self):
        c = dict(id="C", status="verified")
        url = "https://example.org/pkg"
        hit = dict(name="A", url=url, kind="repo", license="AGPL-3.0", archived=True,
                   stars=12, pinned_sha="a"*40)
        answer = dict(verdict="adapt_implementation", problem="重复", expected_gain="简化", cost="迁移", refs=[dict(url=url, stars=500, license="MIT")])
        result = card(c, answer, [hit], "MIT")
        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["refs"][0]["stars"], 12)
        self.assertIn("禁止照抄", result["refs"][0]["license_risk"])
        self.assertIn("归档", result["refs"][0]["maintenance_risk"])
        self.assertEqual(card(c, answer, [], "MIT")["refs"][0]["status"], "unverified")
        answer["refs"][0]["kind"] = "stdlib"
        self.assertEqual(card(c, answer, [], "MIT")["status"], "unverified")
        answer["refs"][0]["url"] = "https://docs.python.org/3/library/functools.html"
        self.assertEqual(card(c, answer, [], "MIT")["status"], "verified")

    def test_config(self):
        path = self.work / "local.json"
        save(path, roles={"analyst": "fake"}, search={"limit": 1})
        c = config(path)
        self.assertEqual(c["roles"]["analyst"], "fake")
        self.assertEqual(c["search"]["limit"], 1)
        self.assertIn("interval", c["search"])
        self.assertEqual(c["record_root"], "~/.optiscout/runs")
        save(path, roles={"reviewer": "codex_script"})
        same = config(path)
        with self.assertRaises(ValueError):
            validate_improve_roles(same)
        same["roles"].update(executor="fake", reviewer="fake")
        with self.assertRaises(ValueError):
            validate_improve_roles(same)
        validate_improve_roles(same, allow_fake=True)
        path.write_text("{}", "utf8")
        with self.assertRaises(ValueError):
            read(path)
