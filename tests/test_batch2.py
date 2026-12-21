"""Batch 1 边界、共享预算与元数据缓存。所有响应均为本地构造。"""
import contextlib
import io
import json
import shutil
import urllib.error
from unittest.mock import patch

from optiscout.backends import FormatError, parse_json
from optiscout.budget import BudgetController, BudgetExceeded
from optiscout.cli import main
from optiscout.common import read, save, validate_config
from optiscout.pipeline import Pipeline, RunOptions
from optiscout.privacy import Sanitizer
from optiscout.scout import card
from optiscout.search import Search, readme_hash
from optiscout.winutil import ProcResult, listening
from test_core import FIX, LocalCase


class BatchCase(LocalCase):
    def setUp(self):
        super().setUp()
        self.target = self.work / "project"
        shutil.copytree(FIX / "sample_project", self.target)
        self.root = self.work / "records"
        self.cfg["record_root"] = str(self.root)
        self.script = self.cfg["backends"]["fake"]["script"]
        self.config_file = self.work / "offline.json"
        self.options = RunOptions(target=str(self.target), offline=True, config=str(self.config_file))
        for name in ("optiscout.search.fetch_json", "optiscout.search.run_process",
                     "optiscout.backends.run_process", "optiscout.backends.magpie"):
            guard = patch(name, side_effect=AssertionError("禁止联网或启动真实模型"))
            guard.start()
            self.addCleanup(guard.stop)

    def cli(self, *args, code=0):
        save(self.config_file, **self.cfg)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = main([str(a) for a in args] + ["--json"])
        result = json.loads(out.getvalue())
        self.assertEqual(rc, code, result.get("error"))
        self.assertEqual(result["ok"], code == 0)
        return result


class RegressionTests(BatchCase):
    def test_f1_mixed_fences(self):
        tick = chr(96) * 3
        tagged = tick + 'json\n{"n":2}\n' + tick
        self.assertEqual(parse_json(tick + 'python\n{"n":1}\n' + tick + "\n" + tagged), {"n": 2})
        self.assertEqual(parse_json(tagged + "\n" + tick + '\n{"n":3}\n' + tick), {"n": 2})
        self.assertEqual(parse_json(tick + tick + 'JSONC\n{"n":4}\n' + tick + tick), {"n": 4})
        with self.assertRaises(FormatError):
            parse_json(tagged + "\n" + tick + 'json\n{"n":3}')

    def test_f2_judge_disabled_keeps_hits(self):
        self.cfg["roles"]["judge"] = "none"
        folder = Pipeline(self.options, self.cfg).execute()
        row = next(r for r in read(folder / "references.json")["cards"] if r["id"] == "C03")
        self.assertEqual(row["refs"][0]["name"], "tenacity")
        self.assertEqual(row["issues"], ["未启用判定，待人工比较"])
        self.assertEqual((row["status"], row["verdict"]), ("unverified", "no_action"))

    def test_f3_preview_guidance(self):
        folder = Pipeline(self.options, self.cfg).execute()
        Pipeline(RunOptions(command="scout", target=str(folder), dry_run=True), self.cfg).execute()
        for command in ("report", "scout"):
            row = self.cli(command, folder / "preview", "--config", self.config_file, code=1)
            self.assertIn("原运行目录", row["error"]["message"])
            self.assertIn(command, row["error"]["message"])

    def test_f4_partial_json(self):
        for exc, code in [(BudgetExceeded(), 1), (KeyboardInterrupt(), 130)]:
            with patch.object(Pipeline, "execute", side_effect=exc):
                result = self.cli("run", self.target, "--config", self.config_file, "--offline", code=code)
            self.assertEqual(result["status"], "partial")

    def test_f5_netstat_ipv6(self):
        for addr in ("[::1]", "[::]"):
            netstat = ProcResult(0, f" TCP  {addr}:4567  [::]:0 LISTENING\n", "", False, 0)
            with patch("optiscout.winutil.os.name", "nt"), patch("optiscout.winutil.run_process", return_value=netstat):
                self.assertTrue(listening("::1", 4567))
                self.assertTrue(listening("localhost", 4567))
                self.assertFalse(listening("localhost", 4568))

    def test_budget_and_config_types(self):
        limits = BudgetController(2, 5)
        limits.reserve("计划")
        with self.assertRaises(BudgetExceeded):
            limits.reserve("1234")
        self.assertEqual((limits.calls_used, limits.input_chars_used), (1, 2))
        limits.reserve("abc")
        with self.assertRaises(BudgetExceeded):
            limits.reserve("")
        patrol = self.cfg["patrol"]
        for table, key, value in [(patrol, "max_push", True), (patrol, "notify", 1),
                                  (patrol, "broad_search_interval_days", -1),
                                  (patrol["budget"], "max_input_chars", float("nan")),
                                  (patrol["budget"], "max_calls", False)]:
            old, table[key] = table[key], value
            with self.assertRaises(ValueError):
                validate_config(self.cfg)
            table[key] = old

    def test_only_verified_tracked_refs(self):
        ref = dict(kind="repo", url="https://github.com/example/repo")
        c = dict(id="C", status="verified")
        a = dict(refs=[ref], verdict="adapt_implementation", expected_gain="减少维护", cost="迁移")
        for tracked, expected in [([], False), ([ref], False), ([dict(ref, status="verified")], True),
                                  ([dict(ref, status="verified", link_safe=False)], False)]:
            row = card(c, a, [], None, tracked_results=tracked)
            self.assertEqual(row["refs"][0]["link_safe"], expected)

    def test_b2_m2_patrol_track_uses_target_license(self):
        from optiscout.patrol import run_patrol
        self.put("project/LICENSE", "MIT License\nPermission is hereby granted, free of charge")
        cfg = dict(self.cfg)
        cfg["search"] = dict(self.cfg["search"], fixtures=json.loads(
            json.dumps(self.cfg["search"]["fixtures"])))
        cfg["search"]["fixtures"]["pypi"]["tenacity"][0]["license"] = "MIT"
        save(self.config_file, **cfg)
        first = run_patrol(self.options, cfg)
        self.assertTrue(first["ok"])
        cfg["search"]["fixtures"]["pypi"]["tenacity"][0]["version"] = "2.5"
        second = run_patrol(self.options, cfg)
        self.assertTrue(second["ok"])
        risk = second["changes"][0]["ref"]["license_risk"]
        self.assertIn("与目标同许可", risk)
        self.assertNotIn("许可信息不足", risk)

    def test_b2_l2_patrol_triggers_auto_init_when_unconfigured(self):
        with patch("optiscout.cli.ensure_local_config",
                   return_value=dict(created=False, existed_before=False, path="x",
                                     summary="无可用后端", missing_hint="请安装任一后端")) as init, \
                patch("optiscout.cli.ROOT", self.work):
            with contextlib.redirect_stdout(io.StringIO()) as out:
                rc = main(["patrol", str(self.target), "--json"])
            result = json.loads(out.getvalue())
            self.assertEqual(rc, 1)
            self.assertFalse(result["ok"])
            init.assert_called_once()


class TrackingTests(BatchCase):
    def setUp(self):
        super().setUp()
        self.cfg["search"].pop("fixtures")
        self.time = 500
        self.waits = []

    def search(self, key):
        def sleep(delay):
            self.waits.append(delay)
            self.time += delay
        return Search(self.cfg["search"], self.work, Sanitizer(self.target, self.cfg), None,
                      record_root=self.root, project_key=key, clock=lambda: self.time, sleeper=sleep)

    def test_renamed_repo_release_and_readme(self):
        import base64
        self.cfg["search"]["track_readme"] = True
        obj = dict(id=42, full_name="example/renamed", default_branch="main", license={"spdx_id": "MIT"})
        data = [obj, {"tag_name": "v2", "published_at": "2026-01-01"}, {"object": {"sha": "a"*40}},
                {"content": base64.b64encode(b"# Features\n- Hello\n# Footer\n1").decode()}]
        with patch("optiscout.search.fetch_json", side_effect=[(d, {"etag": str(i)}, 200)
                                                               for i, d in enumerate(data)]) as fetch:
            row = self.search("demo").track_github(42, "example/original")
        self.assertTrue(fetch.call_args_list[0].args[0].endswith("/repositories/42"))
        self.assertTrue(fetch.call_args_list[1].args[0].endswith("repos/example/renamed/releases/latest"))
        self.assertEqual((row["version"], row["pinned_sha"], row["readme_etag"]), ("v2", "a"*40, "3"))
        self.assertEqual(row["readme_hash"], readme_hash("# 功能\n- HELLO\n# Footer\n2"))
        self.assertEqual(self.waits, [6, 6, 6])

    def test_etag_304_and_history(self):
        obj = {"info": {"name": "demo", "version": "1", "license": "MIT"}}
        search = self.search("demo")
        with patch("optiscout.search.fetch_json", side_effect=[
                (obj, {"ETag": "tag"}, 200), (None, {}, 304),
                ({"info": {"name": "demo", "version": "2"}}, {}, 200)]) as fetch:
            first = search.track_pypi("demo")
            path = next(search.cache_dir.glob("*.json"))
            before = read(path)
            self.assertEqual(self.search("demo").track_pypi("demo"), first)
            self.assertEqual(fetch.call_args.kwargs["etag"], "tag")
            after = read(path)
            self.assertEqual(before["fetched_at"], after["fetched_at"])
            self.assertNotEqual(before["checked_at"], after["checked_at"])
            search.track_pypi("demo")
            self.assertEqual(read(path)["history"][0]["results"]["version"], "1")

    def test_shared_cooldown_and_header_filter(self):
        headers = {"Retry-After": "30", "Authorization": "not-for-disk"}
        error = urllib.error.HTTPError("local", 429, "", headers, None)
        with patch("optiscout.search.fetch_json", side_effect=error) as fetch:
            with self.assertRaises(urllib.error.HTTPError):
                self.search("one").track_npm("@scope/demo")
            with self.assertRaises(TimeoutError):
                self.search("two").track_npm("demo")
            fetch.assert_called_once()
            self.assertTrue(fetch.call_args.args[0].endswith("/%40scope%2Fdemo/latest"))
        path = self.root / "_projects/_rate_limit.json"
        row = read(path)["providers"]["npm"]
        self.assertTrue(row["limited"])
        self.assertEqual(row["reset_at"], 530)
        self.assertNotIn("not-for-disk", path.read_text("utf8"))

    def test_remaining_zero_shared_interval_and_reset(self):
        with patch("optiscout.search.fetch_json", side_effect=[
                ({"version": "1"}, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "508"}, 200),
                ({"version": "2", "deprecated": "retired"}, {}, 200)]):
            self.search("a").track_npm("demo")
            self.assertTrue(self.search("b").track_npm("demo")["archived"])
        self.assertEqual(self.waits, [8])

    def test_b2_m1_orphan_etag_not_sent_without_local_cache(self):
        obj = {"info": {"name": "demo", "version": "1.2", "license": "MIT"}}
        with patch("optiscout.search.fetch_json", return_value=(obj, {"ETag": "fresh-tag"}, 200)) as fetch:
            row = self.search("orphan").track_pypi("demo", etag="stale-orphan-etag")
        self.assertIsNone(fetch.call_args.kwargs["etag"])
        self.assertEqual(row["version"], "1.2")

    def test_b2_m3_and_l1_no_release_fallback_and_bad_readme(self):
        self.cfg["search"]["track_readme"] = True
        repo = dict(id=77, full_name="example/no-rel", default_branch="release/v1",
                    pushed_at="2026-02-01T00:00:00Z", license={"spdx_id": "MIT"})
        not_found = urllib.error.HTTPError("https://api.github.com", 404, "not found", {}, None)
        sha = "b" * 40
        for bad_readme in ({"encoding": "none", "size": 2_000_000}, {"encoding": "base64", "content": "!!!bad!!!"}):
            with patch("optiscout.search.fetch_json", side_effect=[
                    (repo, {}, 200), not_found, ({"object": {"sha": sha}}, {}, 200), (bad_readme, {}, 200)]) as fetch:
                row = self.search("norel-" + str(bad_readme["encoding"])).track_github(77, "example/no-rel")
            self.assertEqual(row["version"], sha)
            self.assertIsNone(row["readme_hash"])
            self.assertTrue(fetch.call_args_list[2].args[0].endswith("/git/ref/heads/release/v1"))
