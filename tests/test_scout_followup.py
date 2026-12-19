"""侦察报告的回归用例。只使用临时项目、模拟数据和本地替身。"""
from dataclasses import replace
from unittest.mock import patch

from optiscout import scan
from optiscout.backends import Backend
from optiscout.common import read
from optiscout.patrol import _judge, _register, run_patrol
from optiscout.pipeline import Pipeline, run_pipeline
from optiscout.search import Search
from optiscout.winutil import ProcResult
from test_batch2 import BatchCase


class FollowupTests(BatchCase):
    def test_retry_incomplete_search_without_rescanning(self):
        def limited(search, provider, raw, target, **kwargs):
            search.queries.append(dict(provider=provider, target=target, query=raw,
                                       raw=raw, reasons=[], status="HTTP 429"))
            return []
        with patch.object(Search, "query", limited):
            first = run_patrol(self.options, self.cfg)
        self.assertFalse(first["ok"])
        self.assertIn("基线检索未完成", first["error"]["message"])
        with patch.object(Pipeline, "scan", side_effect=AssertionError("不应重扫")):
            second = run_patrol(replace(self.options, run_dir=first["run_dir"]), self.cfg)
        self.assertTrue(second["ok"], second["error"])
        self.assertTrue(second["is_initial_baseline"])

    def test_separate_patrol_modes(self):
        simulated = run_patrol(self.options, self.cfg)
        self.assertTrue(simulated["ok"])
        # 无模型、无检索来源，模拟正式模式的本地空项目。
        self.cfg["search"].pop("fixtures")
        self.cfg["search"]["providers"] = []
        self.cfg["roles"].update(analyst="none", scout="none", judge="none")
        live = run_patrol(replace(self.options, offline=False), self.cfg)
        self.assertTrue(live["ok"], live["error"])
        self.assertTrue(live["is_initial_baseline"])
        self.assertNotEqual(live["baseline_run"], simulated["baseline_run"])
        self.assertFalse(run_patrol(replace(self.options, offline=False), self.cfg)["is_initial_baseline"])

    def test_mixed_mode_resume_rejects_changed_model_before_calls(self):
        options = replace(self.options, offline=False)
        first = run_patrol(options, self.cfg, max_calls=0)
        self.assertEqual(first["status"], "partial")
        self.cfg["roles"]["analyst"] = "codex_exec"
        with patch.object(Backend, "call", side_effect=AssertionError("不应调用模型")):
            with self.assertRaisesRegex(ValueError, "原模型"):
                run_patrol(replace(options, run_dir=first["run_dir"]), self.cfg)

    def test_changed_source_is_not_silently_reused(self):
        folder = Pipeline(self.options, self.cfg).execute()
        opts = replace(self.options, run_dir=str(folder))
        with patch.object(Backend, "call", side_effect=AssertionError("禁止自动重派")):
            self.assertTrue(run_pipeline(opts, self.cfg)["ok"])
            self.put("project/main.py", "changed")
            result = run_pipeline(opts, self.cfg)
        self.assertFalse(result["ok"])
        self.assertIn("重新扫描", result["error"]["message"])
        self.assertIsNone(result["report"])
        self.assertTrue((folder / "report.md").is_file())

    def test_only_repo_homepages_are_tracked(self):
        state = dict(known_urls=set(), tracked_refs={})
        for path in ("org/repo/?ref=x", "org/repo/blob/main/a.py", "org/repo/issues/1",
                     "topics/python", "org/repo2#readme", "org", "search?q=python"):
            _register(state, dict(url="https://github.com/" + path, status="verified"), None)
        _register(state, dict(url="https://github.com/user/post", kind="article", status="verified"), None)
        self.assertEqual([r["full_name"] for r in state["tracked_refs"].values()], ["org/repo", "org/repo2"])

    def test_web_backend_cache_and_simulation(self):
        self.cfg["roles"].update(scout="none", web="fake", analyst="none", judge="none")
        self.cfg["search"].pop("fixtures")
        self.cfg["search"]["providers"] = ["web"]
        self.cfg["search"]["interval"]["web"] = 0
        folder = self.root / "probe"
        opts = self.options.for_probe("web", "python cache", run_dir=str(folder),
                                      target=str(self.target), offline=True)
        for title in ("alpha", "beta"):
            self.script["web"] = {"results": [dict(title=title, url="https://example.org", summary="ok")]}
            result = run_pipeline(opts, self.cfg)
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["results"][0]["name"], title)
            self.assertTrue(read(folder / "state.json")["simulated"])
        self.cfg["role_options"] = {"web": {"model": "different-model"}}
        switched = run_pipeline(opts, self.cfg)
        self.assertEqual(switched["query_status"], "模拟")
        self.assertEqual(run_pipeline(opts, self.cfg)["query_status"], "缓存")
        self.cfg["roles"].update(scout="fake", web="codex_exec")
        self.assertFalse(run_pipeline(opts, self.cfg)["ok"])

    def test_patrol_judge_controls_validation(self):
        for judge in ("none", "fake"):
            for patrol in ("none", "fake"):
                with self.subTest(judge=judge, patrol=patrol):
                    self.cfg["roles"].update(judge=judge, patrol_judge=patrol)
                    pipe = Pipeline(replace(self.options, command="patrol"), self.cfg)
                    self.script["patrol_judge"] = {}
                    doc = {"changes": []}
                    if patrol == "fake":
                        with self.assertRaisesRegex(ValueError, "判定缺项"):
                            _judge(pipe, [{"id": "P01"}], doc, {})
                    else:
                        _judge(pipe, [{"id": "P01"}], doc, {})
                        self.assertEqual(doc["changes"][0]["summary"], "未启用判定，待人工比较")

    def test_git_failures_are_not_clean_results(self):
        with patch("optiscout.scan.shutil.which", return_value="git"):
            for code, timed in ((0, False), (1, False), (128, False), (-1, True)):
                with patch("optiscout.scan.run_process", return_value=ProcResult(code, "", "", timed, 0)):
                    if code in (0, 1):
                        self.assertEqual(scan.git(self.target, "check-ignore", "."), "")
                    else:
                        with self.assertRaisesRegex(ValueError, "check-ignore"):
                            scan.git(self.target, "check-ignore", ".")
                    if code:
                        with self.assertRaisesRegex(ValueError, "status"):
                            scan.git(self.target, "status", "--porcelain")

    def test_limit_before_verification(self):
        self.script["analyst"]["candidates"] *= 10
        for limit in (0, 1, 10):
            with self.subTest(limit=limit), patch("optiscout.pipeline.verify", wraps=scan.verify) as verify:
                opts = replace(self.options, command="scan", max_candidates=limit)
                folder = Pipeline(opts, self.cfg).execute()
                self.assertEqual(verify.call_count, limit)
                self.assertEqual(len(read(folder / "candidates.json")["candidates"]), limit)
