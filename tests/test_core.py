import copy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from optiscout.common import ROOT, config, prompt_json, read, save, validate_improve_roles
from optiscout.dependencies import dependency_delta, lock_packages
from optiscout.scan import git
from optiscout.winutil import run_process
from optiscout.privacy import Sanitizer, redact, valid_url
from optiscout.scan import analyst_profile, baseline, excerpts, profile, verify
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
        self.cfg["record_root"] = str(self.work / "runs")

    def put(self, rel, text):
        file = self.work / rel
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, "utf8")
        return file


class ScanTests(LocalCase):
    def test_small_snapshots_skip_compression(self):
        self.put("app.py", "pass\n" * 2500)
        with patch("optiscout.scan.shutil.which", return_value=None), \
                patch("optiscout.scan.zlib.compress", side_effect=AssertionError("小项目不压缩")):
            _, source = profile(self.work, self.cfg, compact=True)
        self.assertEqual(len(source["app.py"].splitlines()), 2500)

    @patch("optiscout.scan.COMPACT_AFTER", 0)
    def test_compact_snapshot_matches_original_after_disk_changes(self):
        item = self.cfg["backends"]["fake"]["script"]["analyst"]["candidates"][0]
        main = self.put("main.py", "\n"*9 + item["evidence"] + "\n" + "# 中文行 🐍\n"*1200)
        self.put("empty.py", "")
        self.put("LICENSE", "MIT\n" + "notice\n"*2000)
        self.put("sub/x.py", "password='sensitive-value'\n" + "print(1)\n"*600)
        with patch("optiscout.scan.shutil.which", return_value=None):
            p, raw = profile(self.work, self.cfg)
            q, compact = profile(self.work, self.cfg, compact=True)
        main.write_text("different", "utf8")
        self.assertEqual(p, q)
        self.assertEqual(dict(compact), raw)
        self.assertEqual(q["license"], "MIT")
        self.assertEqual(verify(item, compact), verify(item, raw))
        for budget in (0, 6, 512, 60000):
            ix, iy = [], []
            self.assertEqual(excerpts(compact, budget, index=ix), excerpts(raw, budget, index=iy))
            self.assertEqual(ix, iy)
        self.assertNotIn("sensitive-value", str(excerpts(compact, 60000)))

    @patch("optiscout.scan.COMPACT_AFTER", 0)
    def test_compact_path_operations_do_not_expand_all_sources(self):
        import zlib
        for i in range(20):
            self.put(f"src/file{i}.py", "pass\n"*2000)
        with patch("optiscout.scan.shutil.which", return_value=None), \
                patch("optiscout.scan.zlib.decompress", wraps=zlib.decompress) as unpack:
            _, source = profile(self.work, self.cfg, compact=True)
            self.assertIn("src/file2.py", source)
            changed = source.subset(["src/file2.py"])
            self.assertEqual(list(changed), ["src/file2.py"])
            self.assertEqual(len(source), 20)
            unpack.assert_not_called()
            self.assertEqual(len(excerpts(source, 128)), 1)
            self.assertEqual(unpack.call_count, 1)
            expected = (self.work / "src/file2.py").read_bytes().decode("utf8")
            self.assertEqual(changed["src/file2.py"], expected)
            self.assertEqual(unpack.call_count, 2)

    def test_lock_files_are_local_version_snapshots(self):
        npm = '{"packages":{"":{"name":"demo"},"node_modules/a":{"version":"1.2.3"},"node_modules/@scope/b":{"version":"2.0.0"}}}'
        self.assertEqual(lock_packages("package-lock.json", npm), ["@scope/b 2.0.0", "a 1.2.3"])
        cargo = '[[package]]\nname = "a"\nversion = "1.2.3"\n\n[[package]]\nname = "b"\nversion = "0.4.0"\n'
        self.assertEqual(lock_packages("Cargo.lock", cargo), ["a 1.2.3", "b 0.4.0"])
        with self.assertRaises(ValueError):
            lock_packages("uv.lock", '[[package]]\nname = "a"\nversion = "git+https://example.org/a"\n')

    def test_lock_formats_keep_versions_but_never_include_registry_locations(self):
        npm = ('{"dependencies":{"a":{"version":"1.0.0","dependencies":{"b":{"version":"2.1.0"}}},'
               '"b":{"version":"2.0.0","resolved":"https://registry.invalid/opaque-path"}}}')
        self.put("app/npm-shrinkwrap.json", npm)
        self.put("app/Package-Lock.JSON", '{"packages":{"node_modules/a":{"version":"1.0.0"},'
                 '"node_modules/local":{"link":true,"resolved":"../local"},'
                 '"node_modules/b/node_modules/a":{"version":"1.0.0"}},'
                 '"dependencies":{"ignored":{"version":"3.0.0"}}}')
        self.put("python/uv.lock", '[[package]]\nname="root"\nsource={virtual="."}\n'
                 '[[package]]\nname="a"\nversion="1.0+cpu"\nsource={registry="https://registry.invalid"}\n')
        self.put("python/poetry.lock", '[[package]]\nname="b"\nversion="1.0rc1"\n')
        p, source = profile(self.work, self.cfg)
        self.assertFalse(p["warnings"])
        self.assertEqual(p["locked_dependencies"], {
            "app/npm-shrinkwrap.json": ["a 1.0.0", "b 2.0.0", "b 2.1.0"],
            "app/Package-Lock.JSON": ["a 1.0.0"],
            "python/uv.lock": ["a 1.0+cpu"], "python/poetry.lock": ["b 1.0rc1"]})
        self.assertFalse(p["dependencies"])
        self.assertNotIn("registry.invalid", str(p))
        self.assertNotIn("locked_dependencies", analyst_profile(p))
        self.assertEqual(excerpts(source, 60000), {})

    def test_large_or_invalid_files_are_not_treated_as_removing_every_package(self):
        manifest = self.put("package.json", '{"dependencies":{"a":"1"}}')
        p, _ = profile(self.work, self.cfg)
        self.cfg["max_file_bytes"] = 100
        for content in (b" " * 101, b"\xff", b"\0x"):
            manifest.write_bytes(content)
            damaged, _ = profile(self.work, self.cfg)
            self.assertTrue(damaged["warnings"])
            self.assertEqual(damaged["unparsed_manifests"], ["package.json"])
            d, _ = dependency_delta(dict(baseline_dependencies=p["dependencies"]), damaged, {"package.json"})
            self.assertEqual((d["removed"], d["uncompared_manifests"]), (0, 1))

    def test_analyst_profile_caps_large_dependency_list(self):
        data = dict(name="demo", languages={}, plugins=[], license=None,
                    dependencies=[dict(file="requirements.txt", group="pip", spec=f"pkg-{i}==1")
                                  for i in range(1000)], files=1, lines=1, entries=[], tests=[], warnings=[])
        view = analyst_profile(data)
        self.assertLessEqual(len(view["dependencies"]), 120)
        self.assertEqual(view["dependencies_omitted"], 880)
        self.assertEqual(len(data["dependencies"]), 1000)
        data["dependencies"][0]["spec"] = "<" * 5000
        view = analyst_profile(data)
        self.assertEqual(view["dependencies_omitted"], 881)
        self.assertLessEqual(len(prompt_json(view["dependencies"])), 12000)
        self.assertEqual(view["dependencies"][-1]["spec"], "pkg-999==1")

    def test_dependency_delta_pairs_versions_without_sending_full_manifest(self):
        before = dict(baseline_dependencies=[
            dict(file="requirements.txt", group="pip", spec="a==1.0"),
            dict(file="requirements.txt", group="pip", spec="keep==1.0"),
        ], baseline_locks={"package-lock.json": ["a 1.0.0"]})
        profile = dict(dependencies=[
            dict(file="requirements.txt", group="pip", spec="a==2.0"),
            dict(file="requirements.txt", group="pip", spec="keep==1.0"),
        ], locked_dependencies={"package-lock.json": ["a 2.0.0"]})
        delta, names = dependency_delta(before, profile, {"requirements.txt": "x", "package-lock.json": "y"})
        self.assertEqual(delta["updated"], 2)
        self.assertEqual({row["file"] for row in delta["items"]}, {"requirements.txt", "package-lock.json"})
        self.assertIn("a", names)
        self.assertNotIn("keep", names)

    def test_python_dependency_identity_keeps_original_declarations(self):
        for file, before, after in [
            ("requirements-dev.txt", "Friendly.Bard==1", "friendly--bard~=2.0"),
            ("sub/pyproject.toml", " friendly_bard[cli]>=1", "Friendly.Bard[cli]~=2.0"),
            ("uv.lock", "Friendly.Bard 1.0", "friendly-bard 2.0"),
            ("sub/poetry.lock", "Friendly.Bard 1.0", "friendly_bard 2.0"),
        ]:
            with self.subTest(file=file):
                if file.endswith(".lock"):
                    old = dict(baseline_locks={file: [before]})
                    new = dict(dependencies=[], locked_dependencies={file: [after]})
                else:
                    old = dict(baseline_dependencies=[dict(file=file, group="dev", spec=before)])
                    new = dict(dependencies=[dict(file=file, group="dev", spec=after)])
                delta, names = dependency_delta(old, new, {file})
                self.assertEqual((delta["updated"], delta["added"], delta["removed"]), (1, 0, 0))
                self.assertEqual((delta["items"][0]["before"], delta["items"][0]["after"]), (before, after))
                self.assertIn("friendly_bard", names)
                self.assertIn("friendly.bard", names)

    def test_other_ecosystems_preserve_distinct_package_names(self):
        for file, before, after in [("package.json", "@org/a.b 1", "@org/a-b 2"),
                                    ("go.mod", "example.org/a~b v1.0.0", "example.org/a v2.0.0")]:
            with self.subTest(file=file):
                old = dict(baseline_dependencies=[dict(file=file, group="deps", spec=before)])
                new = dict(dependencies=[dict(file=file, group="deps", spec=after)])
                delta, names = dependency_delta(old, new, {file})
                self.assertEqual((delta["updated"], delta["added"], delta["removed"]), (0, 1, 1))
                self.assertIn(before.split()[0], names)

    def test_dependency_delta_counts_duplicates_and_never_pairs_ambiguous_versions(self):
        def rows(*specs):
            return [dict(file="requirements.txt", group="pip", spec=s) for s in specs]
        before = dict(baseline_dependencies=rows("a==1", "a==2", "b", "b"))
        after = dict(dependencies=rows("b", "a==3", "a==4"))
        d, _ = dependency_delta(before, after, {"requirements.txt"})
        self.assertEqual((d["added"], d["removed"], d["updated"]), (2, 3, 0))
        self.assertTrue(all((r["before"] is None) != (r["after"] is None) for r in d["items"]))
        after["dependencies"].reverse()
        self.assertEqual(d, dependency_delta(before, after, {"requirements.txt"})[0])

    def test_dependency_delta_limits_display_not_affected_package_detection(self):
        specs = ["a" + "<" * 2000] + [f"b{i:03}==1" for i in range(100)]
        after = dict(dependencies=[dict(file="requirements.txt", group="pip", spec=s) for s in specs])
        d, names = dependency_delta({}, after, {"requirements.txt"})
        self.assertEqual((d["added"], d["omitted"], len(d["items"])), (101, 77, 24))
        self.assertLessEqual(len(prompt_json(d["items"])), 6000)
        self.assertIn("b099", names)
        self.assertNotIn("b099", str(d["items"]))
        old, _ = dependency_delta({}, dict(dependencies=[], locked_dependencies={"uv.lock": ["a 1"]}), {"uv.lock"})
        self.assertEqual((old["uncompared_locks"], old["added"]), (1, 0))

    def test_go_checksum_versions_are_deduplicated_and_stay_local(self):
        checksum = "h1:" + "A" * 43 + "="
        versions = ["v1.2.0", "v1.3.0-rc.1", "v0.0.0-20220101000000-abcdef123456", "v2.0.0+incompatible"]
        rows = "".join(f"example.org/Org/lib {v}{end} {checksum}\n"
                       for v in versions for end in ("", "/go.mod"))
        for path in ("sub/go.sum", "go.work.sum"):
            self.put(path, rows)
        p, source = profile(self.work, self.cfg)
        self.assertEqual(p["locked_dependencies"],
                         {k: sorted("example.org/Org/lib " + v for v in versions) for k in source})
        self.assertEqual(len(source), 2)
        self.assertNotIn(checksum, str(p))
        self.assertNotIn("example.org/Org", str(analyst_profile(p)))
        self.assertEqual(excerpts(source, 60000), {})
        self.assertEqual(lock_packages("go.sum", ""), [])

    def test_bad_go_checksum_file_cannot_remove_or_inject_modules(self):
        checksum = "h1:" + "A" * 43 + "="
        good = "example.org/lib v1.2.3 " + checksum + "\n"
        for bad in ["broken", "example.org/lib v1.2.3 h1:short", "../file v1.0.0 " + checksum,
                    "example.org/../f v1.0.0 " + checksum, "https://example.org/lib v1.0.0 " + checksum,
                    "example.org/lib v2.3.4/other " + checksum, "example.org/lib invalid " + checksum]:
            with self.subTest(row=bad), self.assertRaises(ValueError):
                lock_packages("go.sum", good + bad)
        self.put("go.sum", good + "bad")
        p, _ = profile(self.work, self.cfg)
        self.assertEqual(p["unparsed_manifests"], ["go.sum"])
        before = dict(baseline_locks={"go.sum": ["example.org/lib v1.0.0"]})
        d, _ = dependency_delta(before, p, {"go.sum"})
        self.assertEqual((d["items"], d["uncompared_locks"]), ([], 1))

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
        self.assertEqual(validate_improve_roles(same), "same_family_independent")
        same["review_policy"] = "cross_family"
        with self.assertRaises(ValueError):
            validate_improve_roles(same)
        same["roles"].update(executor="fake", reviewer="fake")
        with self.assertRaises(ValueError):
            validate_improve_roles(same)
        validate_improve_roles(same, allow_fake=True)
        path.write_text("{}", "utf8")
        with self.assertRaises(ValueError):
            read(path)
