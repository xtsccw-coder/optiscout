import json
import zlib
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from optiscout.backends import Backend
from optiscout.common import digest, read, save
from optiscout.patrol import _affected, dismiss_change, run_patrol
from optiscout.pipeline import Pipeline
from optiscout.records import build_resume_cmd, read_events
from optiscout.scan import SourceSnapshot
from optiscout.webui import run_view
from test_batch2 import BatchCase


class PatrolTests(BatchCase):
    def setUp(self):
        super().setUp()
        self.package = self.cfg["search"]["fixtures"]["pypi"]["tenacity"][0]
        self.package["version"] = "1.0"
        self.peer = self.cfg["search"]["fixtures"]["github"]["python cli cache deduplication"][0]
        self.peer.update(repo_id=42, readme_hash="before")
        self.cfg["judge_batch_size"] = 2

    def patrol(self, **kwargs):
        result = run_patrol(self.options, self.cfg, **kwargs)
        self.assertTrue(result["ok"], result["error"])
        self.path = self.root / "_projects" / result["project_key"] / "patrol_state.simulated.offline.json"
        return result

    def test_large_manifest_changes_are_sent_once_per_batch_and_deferred(self):
        # Exercise batching on directly affected candidates, not an unrelated root manifest.
        source = self.target / "main.py"
        source.write_text(source.read_text("utf8") + "\n# new_lib\n", "utf8")
        deps = "".join(f"example-package-{i:04d}==1.0.0\n" for i in range(1999))
        self.put("project/requirements.txt", deps + "new-lib==1.0\n")
        self.cfg["judge_batch_size"] = 8
        initial = self.patrol()
        self.assertEqual(len(read(self.path)["baseline_dependencies"]), 2000)
        self.assertLess(initial["budget"]["input_chars_used"], 100000)
        self.put("project/requirements.txt", deps + "new-lib==2.0\n")
        before = self.path.read_bytes()
        paused = run_patrol(self.options, self.cfg, max_input_chars=50)
        self.assertEqual(paused["status"], "partial")
        self.assertEqual(before, self.path.read_bytes())
        result = run_patrol(replace(self.options, run_dir=paused["run_dir"]), self.cfg)
        self.assertTrue(result["ok"], result["error"])
        self.assertEqual(len(result["changes"]), 4)
        self.assertLess(result["budget"]["input_chars_used"], 20000)
        self.assertEqual(result["budget"]["calls_used"], 1)
        prompt = next((Path(result["run_dir"]) / "calls").glob("*patrol_judge.prompt.md")).read_text("utf8")
        self.assertEqual(prompt.count("new-lib==2.0"), 1)
        self.assertNotIn("example-package-", prompt)
        self.assertNotIn("example-package-", json.dumps(result["changes"]))
        delta = result["project_changes"]["dependency_delta"]
        self.assertEqual(delta["updated"], 1)
        self.assertEqual(delta["items"][0]["before"], "new-lib==1.0")
        self.assertIn("new-lib==1.0 → new-lib==2.0", Path(result["report_path"]).read_text("utf8"))
        self.assertEqual(result["pending_count"], 1)
        later = self.patrol(max_calls=0)
        self.assertEqual(later["pushed"][0]["dependency_delta"], delta)
        self.assertNotIn("dependency_delta", later["project_changes"])
        self.assertEqual(self.patrol(max_calls=0)["changes"], [])

    def test_go_sum_changes_are_records_not_upgrades(self):
        source = self.target / "main.py"
        source.write_text(source.read_text("utf8") + "\n# example.com/lib\n", "utf8")
        checksum = "h1:" + "A" * 43 + "="
        lock = self.put("project/go.sum", f"example.com/lib v1.0.0 {checksum}\n")
        self.patrol()
        lock.write_text(f"example.com/lib v1.1.0 {checksum}\nexample.com/lib v1.1.0/go.mod {checksum}\n", "utf8")
        current = self.patrol()
        delta = current["project_changes"]["dependency_delta"]
        self.assertEqual((delta["added"], delta["removed"], delta["updated"]), (1, 1, 0))
        self.assertEqual({r["group"] for r in delta["items"]}, {"go_sum"})
        self.assertIn("Go 校验记录", Path(current["report_path"]).read_text("utf8"))
        prompts = list((Path(current["run_dir"]) / "calls").glob("*patrol_judge.prompt.md"))
        self.assertTrue(prompts)
        for path in prompts:
            self.assertNotIn(checksum, path.read_text("utf8"))
        later = self.patrol(max_calls=0)
        self.assertEqual(len(later["pushed"]), current["pending_count"])
        self.assertNotIn("dependency_delta", later["project_changes"])
        self.assertTrue(all(row["dependency_delta"] == delta for row in later["pushed"]))
        self.assertEqual(self.patrol(max_calls=0)["changes"], [])

    def test_compatible_release_rechecks_only_the_relevant_candidate(self):
        manifest = self.put("project/requirements.txt", "tenacity~=8.0\n")
        self.patrol()
        manifest.write_text("tenacity~=9.0\n", "utf8")
        result = self.patrol()
        self.assertEqual([c["candidate_id"] for c in result["changes"]], ["C03"])
        self.assertEqual(result["changes"][0]["change_type"], "dependency_changed")
        self.assertEqual(result["budget"]["calls_used"], 1)
        self.assertEqual(self.patrol(max_calls=0)["changes"], [])

    def test_shared_source_is_checked_once_per_patrol(self):
        # 同一个文件内有多条建议；命中和未命中都只需检查一次，下次巡逻重新判断。
        candidates = {str(n): dict(status="verified", locations=[f"app.py:{n}"], title="示例")
                      for n in range(1, 11)}
        source = SourceSnapshot({"app.py": zlib.compress(b"from sample_lib import retry")})
        for name, expected in (("sample_lib", set(candidates)), ("unrelated", set())):
            with self.subTest(name=name), patch("optiscout.scan.zlib.decompress", wraps=zlib.decompress) as unpack:
                actual = _affected(candidates, {name}, {"requirements.txt"}, source, set())
                self.assertEqual(actual, expected)
                self.assertEqual(unpack.call_count, 1)

    def test_normalized_package_references_are_specific_to_pypi(self):
        python = self.put("project/requirements.txt", "friendly-bard~=1.0\n")
        npm = self.put("project/package.json", '{"dependencies":{"other-lib":"1"}}')
        self.patrol()
        state = read(self.path)
        # 唯一的关联是旧卡片中的参考名称，清单和卡片都可能有不同拼写。
        refs = {"C01": ("pypi.org", "Friendly.Bard"), "C02": ("pypi.org", "Friendly--Bard"),
                "C03": ("www.npmjs.com", "friendly.bard"), "G01": ("pypi.org", "Other.Lib")}
        for candidate in state["candidates"].values():
            host, name = refs[candidate["id"]]
            candidate["card"]["refs"] = [dict(package_name=name, url=f"https://{host}/{name}", status="verified")]
        save(self.path, **state)
        python.write_text("friendly_bard~=2.0\n", "utf8")
        npm.write_text('{"dependencies":{"other-lib":"2"}}', "utf8")
        self.assertCountEqual([c["candidate_id"] for c in self.patrol()["changes"]], ["C01", "C02"])

    def test_lock_only_change_is_visible_without_an_open_candidate(self):
        self.options = replace(self.options, max_candidates=0)
        self.cfg["max_feature_gaps"] = 0
        lock = self.put("project/uv.lock", '[[package]]\nname="a"\nversion="1.0"\n')
        self.patrol()
        lock.write_text('[[package]]\nname="a"\nversion="1.1"\n', "utf8")
        result = self.patrol(max_calls=0)
        self.assertFalse(result["changes"])
        self.assertIn("依赖", result["summary"])
        view = run_view(self.cfg, Path(result["run_dir"]))
        details = view["patrol"]["project_changes"]["dependency_delta"]
        self.assertEqual(details["items"], [dict(file="uv.lock", group="lock", before="a 1.0", after="a 1.1")])
        self.assertIn("a 1.0 → a 1.1", Path(result["report_path"]).read_text("utf8"))

    def test_lockfile_followup_rejects_obsolete_pending_changes(self):
        self.cfg["patrol"]["max_push"] = 0
        lock = self.put("project/package-lock.json", '{"packages":{"node_modules/other":{"version":"1.0.0"}}}')
        self.patrol()
        lock.write_text('{"packages":{"node_modules/other":{"version":"2.0.0"}}}', "utf8")
        first = self.patrol()
        # An unrelated root dependency stays visible in the summary, without alerting every candidate.
        self.assertEqual(first["pending_count"], 0)
        self.assertEqual(first["project_changes"]["dependency_delta"]["updated"], 1)
        self.cfg["patrol"]["max_push"] = 5
        lock.write_text('{"packages":{"node_modules/other":{"version":"2.0.0"},'
                        '"node_modules/tenacity":{"version":"1.0.0"}}}', "utf8")
        current = self.patrol()
        self.assertEqual([c["candidate_id"] for c in current["pushed"]], ["C03"])
        self.assertEqual(current["pushed"][0]["dependency_delta"]["added"], 1)
        self.assertEqual(current["pending_count"], 0)

    def test_broken_manifest_and_lock_recovery_never_fabricate_changes(self):
        manifest = self.put("project/package.json", '{"dependencies":{"a":"^1","b":"2"}}')
        lock = self.put("project/Cargo.lock", '[[package]]\nname="demo"\nversion="1.0"\n')
        self.patrol()
        for package, cargo in [('{"dependencies":{"a":"1"},"devDependencies":false}', '[[package]'),
                               ('{"dependencies":{"a":"^2"}}', '[[package]]\nname="demo"\nversion="2.0"\n')]:
            manifest.write_text(package, "utf8")
            lock.write_text(cargo, "utf8")
            delta = self.patrol()["project_changes"]["dependency_delta"]
            self.assertEqual((delta["uncompared_manifests"], delta["uncompared_locks"]), (1, 1))
            self.assertEqual(delta["items"], [])
        lock.write_text('[[package]]\nname="demo"\nversion="3.0"\n', "utf8")
        delta = self.patrol()["project_changes"]["dependency_delta"]
        self.assertEqual(delta["items"][0]["before"], "demo 2.0")
        self.assertEqual(delta["items"][0]["after"], "demo 3.0")

    def test_patrol_initial_baseline_no_push(self):
        result = self.patrol()
        self.assertTrue(result["is_initial_baseline"])
        self.assertEqual((result["changes"], result["pushed"]), ([], []))
        self.assertIn("已记录当前版本，下次巡逻会列出变化。", Path(result["report_path"]).read_text("utf8"))
        self.assertTrue(read(self.path)["last_tracked"])
        self.assertTrue(read(self.path)["last_wide_search"])
        self.assertEqual(read(Path(result["run_dir"]) / "state.json")["kind"], "patrol")

    def test_patrol_zero_model_calls_when_unchanged(self):
        self.patrol()
        with patch.object(Backend, "call", side_effect=AssertionError("不应调模型")) as call:
            self.assertEqual(self.patrol()["budget"]["calls_used"], 0)
            call.assert_not_called()

    def test_patrol_no_duplicate_alerts(self):
        self.patrol()
        self.package["version"] = "1.5"
        row = self.patrol()["pushed"][0]
        self.assertEqual(row["fingerprint"], digest([row["candidate_key"], row["ref_uid"], "new_version", "1.5"]))
        second = self.patrol()
        self.assertFalse(second["pushed"] or second["changes"])
        self.assertEqual(second["budget"]["calls_used"], 0)

    def test_dismiss_by_target_does_not_read_source(self):
        self.patrol()
        self.package["version"] = "1.5"
        row = self.patrol()["pushed"][0]
        with patch("optiscout.patrol.profile", side_effect=AssertionError("不应重新扫描")):
            result = dismiss_change(row["id"], cfg=self.cfg, target=self.target)
        self.assertIn(row["fingerprint"], read(self.path)["dismissed"])
        self.assertTrue(result["run_dir"])

    def test_patrol_dismiss_and_retrigger_on_new_evidence(self):
        self.patrol()
        self.package["version"] = "1.5"
        result = self.patrol()
        dismiss_change("P01", "暂缓", cfg=self.cfg, run_dir=result["run_dir"])
        doc = read(Path(result["run_dir"]) / "patrol.json")
        self.assertTrue(doc["changes"][0]["dismissed"])
        self.assertEqual(doc["pushed"], [])
        state = read(self.path)
        self.assertEqual(next(iter(state["dismissed"].values()))["reason"], "暂缓")
        state["reported_fingerprints"].clear()
        next(r for r in state["tracked_refs"].values() if r["provider"] == "pypi")["version"] = "1.0"
        save(self.path, **state)
        self.assertEqual(self.patrol()["budget"]["calls_used"], 0)
        self.package["version"] = "2.0"
        self.assertEqual(self.patrol()["pushed"][0]["key_new_value"], "2.0")

    def test_patrol_budget_partial_and_resume(self):
        self.patrol()
        before = self.path.read_bytes()
        self.cfg["judge_batch_size"] = 1
        self.package.update(version="1.2", license="AGPL-3.0")
        result = run_patrol(self.options, self.cfg, max_calls=1, force_broad=True)
        folder = Path(result["run_dir"])
        self.assertEqual(result["status"], "partial")
        self.assertTrue(read(folder / "patrol.json")["incomplete"])
        self.assertEqual(len(read(folder / "patrol_checkpoint.json")["changes"]), 1)
        md = (folder / "patrol.md").read_text("utf8")
        self.assertIn("【未查完】", md.splitlines()[0])
        self.assertNotIn("无变化", md)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertIn("budget_exceeded", [e["event"] for e in read_events(folder)])
        state = read(folder / "state.json")
        cmd = build_resume_cmd(state, command="patrol", target=str(self.target), run_dir=folder)
        self.assertIn(f'--run-dir "{folder}"', cmd)
        self.assertIn("--offline", cmd)
        complete = run_patrol(replace(self.options, run_dir=str(folder), offline=False), self.cfg, max_calls=2)
        self.assertEqual(complete["status"], "done", complete["error"])
        self.assertEqual(complete["budget"]["calls_used"], 1)
        self.assertFalse(complete["incomplete"])
        self.assertEqual(len(complete["pushed"]), 2)
        self.assertEqual(read(self.path)["baseline_run"], str(folder))

    def test_initial_budget_partial_then_resume(self):
        result = run_patrol(self.options, self.cfg, max_input_chars=1)
        self.assertEqual(result["status"], "partial")
        self.assertFalse(list(self.root.rglob("patrol_state.simulated.offline.json")))
        opts = replace(self.options, run_dir=result["run_dir"])
        complete = run_patrol(opts, self.cfg)
        self.assertTrue(complete["ok"], complete["error"])
        self.assertTrue(complete["is_initial_baseline"])

    def test_incremental_changes_fix_and_dependency_review(self):
        self.put("project/unchanged.py", "pass")
        self.put("project/removed.py", "pass")
        self.patrol()
        path = self.target / "main.py"
        path.write_text(path.read_text("utf8").replace("_cache[n] = _cache.pop(n)", "pass"), "utf8")
        (self.target / "removed.py").unlink()
        self.put("project/other.py", "pass")
        self.put("project/requirements.txt", "tenacity==1.0")
        result = self.patrol()
        delta = result["project_changes"]
        self.assertTrue(delta["deps_changed"])
        self.assertEqual(delta["modified"], ["main.py"])
        self.assertEqual(delta["deleted"], ["removed.py"])
        snippets = read(Path(result["run_dir"]) / "scan_input.json")["snippets"]
        self.assertEqual(set(snippets), {"main.py", "other.py"})
        c = next(c for c in read(self.path)["candidates"].values() if c["id"] == "C01")
        self.assertEqual(c["lifecycle_status"], "fixed")
        self.assertTrue(any(c["change_type"] == "dependency_changed" for c in result["changes"]))

    def test_readme_rank_and_broad_new_ref(self):
        peers = self.cfg["search"]["fixtures"]["github"]["python cli cache deduplication"]
        peers.append(dict(self.peer, repo_id=43, url="https://github.com/example/other"))
        self.patrol()
        self.peer.update(stars=500, readme_hash="after")
        peers.reverse()
        row = self.patrol(force_broad=True)
        self.assertTrue(row["readme_signals"])
        self.assertEqual(row["changes"], [])
        self.assertEqual(row["budget"]["calls_used"], 0)
        peers.append(dict(self.peer, repo_id=45, url="https://github.com/example/new"))
        self.assertEqual(self.patrol(force_broad=True)["changes"][0]["change_type"], "new_reference")

    def test_three_questions_push_cap_and_maintenance(self):
        self.patrol()
        self.package.update(version="1.2", license="GPL-3.0", last_update="2000-01-01", archived=True)
        self.cfg["patrol"]["max_push"] = 1
        answers = self.script["patrol_judge"]["_by_id"]
        answers["P01"] = dict(answers["*"], cost="待确认")
        result = self.patrol()
        self.assertEqual(result["changes"][0]["decision"], "watch")
        self.assertEqual(len(result["pushed"]), 1)
        self.assertEqual({c["change_type"] for c in result["changes"]},
                         {"new_version", "license_changed", "stale_maintenance", "archived"})

    def test_overflow_is_delivered_once_without_rejudging(self):
        self.cfg["patrol"].update(max_push=1, notify=True)
        self.patrol()
        self.package.update(version="1.2", license="GPL-3.0", last_update="2000-01-01", archived=True)
        first = self.patrol()
        expected = [c["fingerprint"] for c in first["changes"]]
        self.assertEqual(len(expected), 4)
        self.assertEqual(first["pending_count"], 3)
        with patch.object(Backend, "call", side_effect=AssertionError("补发不应调用模型")):
            rows = [first] + [self.patrol() for _ in range(3)]
            self.assertEqual(self.patrol()["changes"], [])
        self.assertEqual([r["pushed"][0]["fingerprint"] for r in rows], expected)
        self.assertEqual([r["pending_count"] for r in rows], [3, 2, 1, 0])
        for row in rows:
            action = row["pushed"][0]
            self.assertIn(row["run_dir"], action["next_cmd"])
            self.assertIn(action, row["changes"])
            events = read_events(row["run_dir"])
            self.assertEqual(sum(e["event"] == "patrol_notification" for e in events), 1)

    def test_deferred_dismissed_and_superseded_are_skipped(self):
        self.cfg["patrol"]["max_push"] = 0
        self.patrol()
        self.package.update(version="1.2", license="GPL-3.0", archived=True)
        first = self.patrol()
        self.assertEqual(first["pushed"], [])
        archive = next(c for c in first["changes"] if c["change_type"] == "archived")
        dismiss_change(archive["id"], "不提醒", cfg=self.cfg, run_dir=first["run_dir"])
        self.package.update(version="1.3")
        self.cfg["patrol"]["max_push"] = 3
        got = self.patrol()
        self.assertEqual([c["key_new_value"] for c in got["pushed"]], ["GPL-3.0", "1.3"])
        self.assertEqual(len(set(c["id"] for c in got["changes"])), 2)
        self.assertFalse(self.patrol()["pushed"])

    def test_deferred_survives_partial_and_preview(self):
        self.cfg["patrol"]["max_push"] = 1
        self.patrol()
        self.package.update(version="1.1", archived=True)
        first = self.patrol()
        self.assertEqual(first["pending_count"], 1)
        before = self.path.read_bytes()
        run_patrol(replace(self.options, dry_run=True), self.cfg)
        self.assertEqual(self.path.read_bytes(), before)
        self.package.update(license="GPL-3.0")
        partial = run_patrol(self.options, self.cfg, max_calls=0)
        self.assertEqual(partial["status"], "partial")
        self.assertEqual(self.path.read_bytes(), before)
        done = run_patrol(replace(self.options, run_dir=partial["run_dir"]), self.cfg)
        self.assertTrue(done["ok"], done["error"])
        self.assertEqual(done["pushed"][0]["change_type"], "archived")
        self.assertEqual(done["pending_count"], 1)
        self.assertEqual(self.patrol()["pushed"][0]["change_type"], "license_changed")

    def test_dry_failure_and_tamper_preserve_baseline(self):
        self.patrol()
        before = self.path.read_bytes()
        self.package["version"] = "2"
        run_patrol(replace(self.options, dry_run=True), self.cfg)
        self.assertEqual(before, self.path.read_bytes())
        def tamper(*args, **kwargs):
            self.put("project/keep.py", "preserve")
            raise RuntimeError("模拟失败")
        with patch.object(Backend, "call", side_effect=tamper):
            result = run_patrol(self.options, self.cfg)
        self.assertEqual(result["status"], "failed")
        self.assertTrue(result["tamper_warning"])
        self.assertTrue((self.target / "keep.py").exists())
        self.assertEqual(before, self.path.read_bytes())

    def test_existing_full_run_is_reused(self):
        folder = Pipeline(self.options, self.cfg).execute()
        row = self.patrol(max_calls=0)
        self.assertEqual(row["baseline_run"], str(folder))
        self.assertEqual(row["budget"]["calls_used"], 0)

    def test_newer_full_run_and_local_notifications(self):
        self.patrol()
        self.put("project/requirements.txt", "tenacity==1")
        full = Pipeline(self.options, self.cfg).execute()
        self.assertEqual(self.patrol(max_calls=0)["baseline_run"], str(full))
        self.cfg["patrol"]["notify"] = True
        self.put("project/requirements.txt", "tenacity==2")
        result = self.patrol()
        self.assertEqual([c["candidate_id"] for c in result["changes"]], ["C03"])
        events = read_events(result["run_dir"])
        self.assertEqual(len([e for e in events if e["event"] == "patrol_notification"]), 1)

    def test_stdlib_runtime_and_incremental_failure(self):
        self.put("project/.python-version", "3.11")
        self.patrol()
        self.put("project/.python-version", "3.12")
        result = self.patrol()
        self.assertTrue(any(c["change_type"] == "stdlib_feature" for c in result["changes"]))
        before = self.path.read_bytes()
        self.put("project/new.py", "pass")
        self.script["analyst"] = {}
        self.assertEqual(run_patrol(self.options, self.cfg)["status"], "failed")
        self.assertEqual(before, self.path.read_bytes())

    def test_failed_baseline_rebuilt_no_push(self):
        result = self.patrol()
        path = Path(result["run_dir"]) / "state.json"
        save(path, **dict(read(path), status="failed"))
        self.package["version"] = "5"
        latest = self.patrol()
        self.assertTrue(latest["is_initial_baseline"])
        self.assertEqual(latest["pushed"], [])
