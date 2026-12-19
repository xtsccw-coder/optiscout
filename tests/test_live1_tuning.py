import contextlib
import copy
import os
import shutil
from pathlib import Path
from unittest.mock import patch

from optiscout.backends import Backend
from optiscout.common import ROOT, config, read, resolve_role, validate_config
from optiscout.pipeline import Pipeline, RunOptions
from optiscout.privacy import Sanitizer
from optiscout.report import build_report_data
from optiscout.scout import collect, dedupe_feature_gaps, project_hints, scout
from optiscout.search import Search
from optiscout.vocab import (
    CORE_TECH,
    NPM_PACKAGES,
    PYPI_PACKAGES,
    STDLIB_MODULES,
    STDLIB_SYMBOLS,
    TECH,
    VOCAB_META,
)
from optiscout.winutil import ProcResult
from test_core import FIX, LocalCase

LIVE1 = FIX / "live1"


class VocabAndSanitizerTuningTests(LocalCase):
    def test_static_vocab_metadata_and_scale(self):
        self.assertTrue(VOCAB_META["generated_at"])
        self.assertIn("pypi_packages", VOCAB_META["sources"])
        self.assertIn("npm_packages", VOCAB_META["sources"])
        self.assertGreaterEqual(len(STDLIB_MODULES), 150)
        self.assertGreaterEqual(len(STDLIB_SYMBOLS), 500)
        self.assertGreaterEqual(len(PYPI_PACKAGES), 2000)
        self.assertGreaterEqual(len(NPM_PACKAGES), 1500)
        self.assertGreaterEqual(len(TECH), 5000)
        for pkg in ("more-itertools", "pytest-benchmark", "cachetools", "tenacity", "click", "typer"):
            self.assertIn(pkg, PYPI_PACKAGES)
        for sym in ("lru_cache", "dict.fromkeys", "cache_info", "functools", "argparse"):
            self.assertIn(sym, TECH)

    def test_compound_public_identifiers_allowed_and_private_blocked(self):
        self.cfg["private_terms"] = ["redis", "acme-corp"]
        with patch("optiscout.privacy.getpass.getuser", return_value="alice"), \
                patch("optiscout.privacy.socket.gethostname", return_value="workstation-01"):
            s = Sanitizer("company-atlas", self.cfg, ["https://github.com/alice/model-radar.git"])

        # 下划线和点号形式的公开标识符应完整保留
        for query in (
            "python dict.fromkeys preserve order deduplication",
            "python functools lru_cache maxsize",
            "python lru_cache cache_info hits misses",
            "python unique_everseen deduplicate list",
            "python functools.lru_cache unittest.mock.patch str.isdecimal",
        ):
            cleaned, reasons = s.clean(query)
            self.assertEqual(cleaned, query, f"{query} -> {cleaned} ({reasons})")

        # 扩充词表后，私有名、未知私自定义、密钥、主机名、域名与本地文件名仍一律拦截
        blocked_cases = [
            "my_private_cache",
            "acme_order_sync",
            "redis_lru_cache",
            "alice_cache",
            "alice.lru_cache",
            "radar_sync",
            "atlas_cache",
            "workstation-01",
            "secret_cache",
            "api_key.parse",
            "token_info",
            "server.local",
            "cache.internal",
            "python.com",
            "main.py",
            "config.json",
        ]
        for token in blocked_cases:
            cleaned, reasons = s.clean(token)
            self.assertEqual(cleaned, "", f"不应放行 {token}，结果={cleaned!r} reasons={reasons}")
            self.assertTrue(reasons)

    def test_insufficient_query_blocked_and_fallback_to_hints_and_report_marked(self):
        s = Sanitizer("demo_project", self.cfg, [])
        cfg = copy.deepcopy(self.cfg["search"])
        cfg.pop("fixtures")
        sent = []
        search = Search(cfg, self.work, s, None)
        search.providers["github"] = lambda q: sent.append(q) or [
            dict(name="demo/repo", url="https://github.com/demo/repo", kind="repo")
        ]

        # 1) 删掉一半以上的词或仅剩语言名：不发出去，记为“净化后信息不足”
        hits = search.query("github", "python private_a private_b private_c", "C01", check_quality=True)
        self.assertEqual(hits, [])
        self.assertEqual(sent, [])
        self.assertEqual(search.queries[-1]["status"], "已拦截")
        self.assertIn("净化后信息不足", search.queries[-1]["reasons"])

        hits_half = search.query("github", "python unknown_alpha unknown_beta cache", "C01", check_quality=True)
        self.assertEqual(hits_half, [])
        self.assertEqual(sent, [])
        self.assertIn("净化后信息不足", search.queries[-1]["reasons"])

        # 2) 主查询全部信息不足时，改用候选的其他 search_hints 再试并成功
        recovered = collect(
            search,
            "C02",
            ["python mystery_x mystery_y", "python tools"],
            [],
            ["github"],
            fallback_queries=["python unknown_z", "python functools lru_cache maxsize"],
        )
        self.assertEqual(len(recovered), 1)
        self.assertEqual(sent, ["python functools lru_cache maxsize"])

        # 3) 主查询与所有备选 search_hints 都信息不足时，彻底不查并在报告里标出
        sent.clear()
        search2 = Search(cfg, self.work, s, None)
        search2.providers["github"] = lambda q: sent.append(q) or []
        none_hits = collect(
            search2,
            "C09",
            ["python mystery_a mystery_b"],
            [],
            ["github"],
            fallback_queries=["python mystery_c mystery_d"],
        )
        self.assertEqual(none_hits, [])
        self.assertEqual(sent, [])
        self.assertEqual(len(search2.queries), 2)
        self.assertTrue(all("净化后信息不足" in q["reasons"] for q in search2.queries))

        cand = dict(
            id="C09", category="performance", title="自定义内部结构优化", status="verified",
            locations=["main.py:1"], evidence="x = 1", effort="low", risk="low", verify="manual",
            impact={"level": "low", "reason": "内部结构优化"}, issues=[],
        )
        card = dict(
            id="C09", verdict="write_ourselves", status="verified", refs=[], issues=[],
            problem="当前实现偏慢", expected_gain="局部调整后预期提速", cost="改动小", reason="无外部依赖",
        )
        report_data = build_report_data(
            dict(name="demo_project", files=1, lines=10, license="MIT", languages={"Python": {"files": 1, "lines": 10}},
                 plugins=[], entries=["main.py"], tests=[], git={"head": None, "dirty": False}, dependencies=[]),
            [cand],
            dict(cards=[card], competitors=[], comparisons=[]),
            search2.queries,
        )
        self.assertEqual(report_data["items"][0]["search_skipped_reason"], "净化后信息不足，已跳过外部检索")
        self.assertIn("净化后信息不足", report_data["markdown"])
        self.assertTrue(any(u.get("id") == "C09" and "净化后信息不足" in u.get("reason", "")
                            for u in report_data["unverified"]))


class DedupeAndProjectQueryTests(LocalCase):
    def test_live1_dedupe_merges_g01_g02_and_fixes_counts(self):
        profile = read(LIVE1 / "profile.json")
        cands_before = read(LIVE1 / "candidates_before.json")
        refs_before = read(LIVE1 / "references_before.json")

        gaps, cards, dropped = dedupe_feature_gaps(
            cands_before["candidates"], cands_before["feature_gaps"], refs_before["cards"]
        )
        self.assertEqual(dropped, [])
        self.assertEqual([g["id"] for g in gaps], ["G03"])
        by_id = {c["id"]: c for c in cards}
        self.assertNotIn("G01", by_id)
        self.assertNotIn("G02", by_id)
        # G01 的 click、typer 并入 C03，argparse 自动去重
        c03_names = [r["name"] for r in by_id["C03"]["refs"]]
        self.assertEqual(c03_names, ["argparse", "click", "typer"])
        # G02 的参考并入 C02 并去重
        c02_names = [r["name"] for r in by_id["C02"]["refs"]]
        self.assertEqual(c02_names, ["functools.lru_cache", "cachetools"])

        items = cands_before["candidates"] + gaps
        report_data = build_report_data(profile, items, dict(refs_before, cards=cards, feature_gaps=gaps), [])
        self.assertEqual(report_data["count"], 7)
        self.assertEqual(report_data["counts"]["replace_with_library"], 2)
        self.assertIn("其中 2 条可直接改用现成库", report_data["summary"])

    def test_dedupe_merges_retry_candidate_and_prefers_stronger_evidence(self):
        cands_before = read(LIVE1 / "candidates_before.json")
        refs_before = read(LIVE1 / "references_before.json")
        g03 = next(g for g in cands_before["feature_gaps"] if g["id"] == "G03")
        g03_card = next(c for c in refs_before["cards"] if c["id"] == "G03")

        # 1) 重试候选与 G03 同主题且同参考库 -> 合并
        retry_cand = dict(
            id="C07", category="reinvented_wheel", title="评估重试库简化退避逻辑",
            locations=["main.py:32"], evidence="time.sleep(2 ** attempt)",
            impact={"level": "med", "reason": "统一重试策略"}, effort="low", risk="low",
            verify="模拟连续超时并验证退避", search_hints=["python retry backoff"], status="verified", issues=[],
        )
        retry_card = dict(
            id="C07", verdict="write_ourselves", status="verified", issues=[],
            problem="退避写死", expected_gain="可配置", cost="低", reason="参数化即可",
            refs=[dict(name="tenacity", url="https://pypi.org/project/tenacity/", kind="library",
                       status="verified", link_safe=True)],
        )
        gaps, cards, dropped = dedupe_feature_gaps([retry_cand], [g03], [retry_card, g03_card])
        self.assertEqual(gaps, [])
        self.assertEqual(dropped, [])
        self.assertEqual([c["id"] for c in cards], ["C07"])
        self.assertEqual({r["name"] for r in cards[0]["refs"]}, {"tenacity", "backoff"})

        # 2) 当 candidate 证据较弱（unverified）而 gap 证据更强（verified）时，保留 gap 并并入 candidate 的参考
        weak_cand = dict(retry_cand, status="unverified", verify="manual")
        weak_card = dict(
            retry_card, status="unverified",
            refs=[dict(name="stamina", url="https://pypi.org/project/stamina/", kind="library",
                       status="verified", link_safe=True),
                  dict(name="tenacity", url="https://pypi.org/project/tenacity/", kind="library",
                       status="verified", link_safe=True)],
        )
        gaps2, cards2, dropped2 = dedupe_feature_gaps([weak_cand], [g03], [weak_card, g03_card])
        self.assertEqual([g["id"] for g in gaps2], ["G03"])
        self.assertEqual(dropped2, ["C07"])
        self.assertEqual([c["id"] for c in cards2], ["G03"])
        self.assertIn("stamina", {r["name"] for r in cards2[0]["refs"]})

    def test_project_hints_and_generic_project_query_blocked(self):
        profile = read(LIVE1 / "profile.json")
        cands = read(LIVE1 / "candidates_before.json")["candidates"]
        hints = project_hints(profile, {"project_hints": []}, cands)
        self.assertTrue(hints)
        self.assertNotIn("python tools", [h.lower() for h in hints])
        self.assertTrue(any(word in hints[0] for word in ("deduplication", "cache", "argparse")))

        # 无插件、无依赖、无候选的空画像不生成泛词查询
        empty_profile = dict(profile, plugins=[], dependencies=[])
        self.assertEqual(project_hints(empty_profile, {"project_hints": []}, []), [])

        # 太泛的项目级查询被拦截
        s = Sanitizer("demo_project", self.cfg, [])
        for raw in ("python cli tools", "python utility library", "python library", "python cli"):
            cleaned, _ = s.clean(raw)
            issues = s.assess_quality(raw, cleaned, scope="project")
            self.assertIn("项目查询过于泛化", issues, raw)
            self.assertIn("净化后信息不足", issues, raw)


class RoleModelAndMergeCallTests(LocalCase):
    def test_default_role_models_and_antigravity_serial_preserved(self):
        default_cfg = config()
        self.assertEqual(default_cfg["judge_batch_size"], 8)
        self.assertEqual(resolve_role(default_cfg, "scout")[1]["model"], "Gemini 4 Neon (High)")
        self.assertEqual(resolve_role(default_cfg, "compare")[1]["model"], "Gemini 4 Neon (XHigh)")
        self.assertEqual(resolve_role(default_cfg, "judge")[1]["model"], "Gemini 4 Neon (XHigh)")

        # 切换 scout 到 codex_exec 时，不应串用 antigravity 的模型名
        switched = copy.deepcopy(default_cfg)
        switched["roles"]["scout"] = "codex_exec"
        self.assertEqual(resolve_role(switched, "scout")[1]["model"], "gpt-6.3-astra")

        # 顶层 role_options 可单独覆盖任意角色的 model 和 effort
        switched["role_options"] = {"analyst": {"model": "gpt-6.3-astra", "effort": "max"}}
        validate_config(switched)
        self.assertEqual(resolve_role(switched, "analyst")[1]["effort"], "max")

        # 无效 role_options 必须被配置校验拒绝
        bad = copy.deepcopy(default_cfg)
        bad["role_options"] = {"scout": {"model": ""}}
        with self.assertRaises(ValueError):
            validate_config(bad)
        bad = copy.deepcopy(default_cfg)
        bad["role_options"] = {"scout": {"max_output_tokens": 0}}
        with self.assertRaises(ValueError):
            validate_config(bad)
        bad = copy.deepcopy(default_cfg)
        bad["backends"]["magpie"]["max_output_tokens"] = 0
        with self.assertRaises(ValueError):
            validate_config(bad)

        if os.name == "nt":
            exe = self.put("agy.exe", "stub")
            ag_cfg = copy.deepcopy(default_cfg["backends"]["antigravity"])
            ag_cfg.update(exe=str(exe), stamp_file=str(self.work / "stamp"))
            b = Backend("antigravity", ag_cfg)
            pfile = self.put("prompt.md", "test")
            seen_models = {}
            for role in ("scout", "compare", "judge"):
                with patch("optiscout.backends.google_signed", return_value=True), \
                        patch("optiscout.backends.serial", return_value=contextlib.nullcontext()) as ser, \
                        patch("optiscout.backends.run_process", return_value=ProcResult(0, '{"response":"{}"}', "", False, 0)) as run:
                    b._launch("x", pfile, self.work, role, "read", 10)
                ser.assert_called_once_with(self.work / "stamp", 10, 10, mutex_name=ag_cfg["mutex_name"])
                cmd = run.call_args.args[0]
                seen_models[role] = cmd[cmd.index("--model") + 1]
            self.assertEqual(seen_models["scout"], "Gemini 4 Neon (High)")
            self.assertEqual(seen_models["compare"], "Gemini 4 Neon (XHigh)")
            self.assertEqual(seen_models["judge"], "Gemini 4 Neon (XHigh)")

    def test_combined_scout_and_empty_peers_skip_extra_calls(self):
        profile = read(LIVE1 / "profile.json")
        cands = read(LIVE1 / "candidates_before.json")["candidates"][:2]
        search_cfg = copy.deepcopy(self.cfg["search"])
        search_cfg["fixtures"] = {"github": {}, "pypi": {}, "npm": {}}
        search = Search(search_cfg, self.work, Sanitizer("demo_project", self.cfg, []), None)

        calls = []
        def fake_model(role, payload):
            calls.append((role, payload.get("scope")))
            if role == "scout" and payload.get("scope") == "project":
                return {
                    "queries": ["python deduplication cache"],
                    "packages": [],
                    "items": {
                        "C01": {"queries": ["python dict.fromkeys preserve order deduplication"], "packages": []},
                        "C02": {"queries": ["python functools lru_cache maxsize"], "packages": []},
                    },
                }
            if role == "judge":
                return {
                    "cards": [
                        {"id": item["candidate"]["id"], "verdict": "write_ourselves", "reason": "ok",
                         "problem": "p", "expected_gain": "g", "cost": "c", "refs": []}
                        for item in payload["items"]
                    ]
                }
            raise AssertionError(f"不应额外调用 {role}")

        refs = scout(profile, cands, search, fake_model, {}, search_cfg, limit=5, only=None)
        # peers 为空跳过 compare，首次 scout 已带 items 跳过第二次 candidates_batch，只调 1 次 scout + 1 次 judge
        self.assertEqual(calls, [("scout", "project"), ("judge", None)])
        self.assertEqual(len(refs["cards"]), 2)


class Live1OfflineReplayTests(LocalCase):
    def test_full_live1_offline_replay(self):
        answers = read(LIVE1 / "answers.json")
        search_fixtures = read(LIVE1 / "search_fixtures.json")
        target = self.work / "demo_project"
        shutil.copytree(FIX / "sample_project", target)
        run_dir = self.work / "replay_run"

        cfg = copy.deepcopy(self.cfg)
        cfg["record_root"] = str(self.work / "records")
        scout_by_id = dict(answers["scout_candidates"]["items"])
        scout_by_id["project"] = answers["scout_project"]
        cfg["backends"]["fake"] = {
            "script": {
                "analyst": answers["analyst"],
                "scout": {"_by_id": scout_by_id},
                "compare": answers["compare"],
                "judge": {"_by_id": answers["judge_by_id"]},
            }
        }
        cfg["search"]["fixtures"] = search_fixtures

        with patch("optiscout.search.get_json", side_effect=AssertionError("禁止联网")), \
                patch("optiscout.search.run_process", side_effect=AssertionError("禁止调外部命令")), \
                patch("optiscout.backends.Backend._launch", side_effect=AssertionError("禁止调真实模型")):
            pipe = Pipeline(RunOptions(command="run", target=str(target), run_dir=str(run_dir), offline=True), cfg)
            pipe.execute()
            res = pipe.result()

        self.assertTrue(res["ok"])
        queries = read(run_dir / "queries.json")["queries"]
        # 1) 泛词项目查询必须被拦截，并自动回退到带主功能词的 project_hints
        proj_gh = [q for q in queries if q["target"] == "project" and q["provider"] == "github"]
        self.assertEqual(proj_gh[0]["status"], "已拦截")
        self.assertIn("项目查询过于泛化", proj_gh[0]["reasons"])
        self.assertEqual(proj_gh[1]["status"], "已拦截")
        self.assertEqual(proj_gh[2]["status"], "模拟")
        self.assertIn("deduplication", proj_gh[2]["query"])

        # 2) 原来被削毁的查询和 PyPI 包现在都完整保留
        by_raw = {(q["target"], q["provider"], q["raw"]): q for q in queries}
        self.assertEqual(by_raw[("C02", "github", "python lru_cache cache_info hits misses")]["query"],
                         "python lru_cache cache_info hits misses")
        self.assertEqual(by_raw[("C02", "github", "python functools lru_cache maxsize")]["query"],
                         "python functools lru_cache maxsize")
        self.assertEqual(by_raw[("C01", "github", "python dict.fromkeys preserve order deduplication")]["query"],
                         "python dict.fromkeys preserve order deduplication")
        self.assertEqual(by_raw[("C01", "github", "python unique_everseen deduplicate list")]["query"],
                         "python unique_everseen deduplicate list")
        self.assertEqual(by_raw[("project", "pypi", "more-itertools")]["query"], "more-itertools")
        self.assertEqual(by_raw[("C06", "pypi", "pytest-benchmark")]["query"], "pytest-benchmark")

        # 3) 重复差距 G01/G02 已合并，报告计数准确（共 7 条，可改用现成库 2 条），且仅调 1 次 judge
        report = res["report"]
        self.assertEqual(report["count"], 7)
        self.assertEqual(report["counts"]["replace_with_library"], 2)
        self.assertIn("其中 2 条可直接改用现成库", report["summary"])
        events = [line for line in (run_dir / "events.jsonl").read_text("utf8").splitlines() if '"role": "judge"' in line and '"model_start"' in line]
        self.assertEqual(len(events), 1)
