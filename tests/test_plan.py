from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from optiscout.backends import Backend
from optiscout.common import read, save
from optiscout.pipeline import Pipeline
from optiscout.plan import approve_plan, list_plans, plan, reject_plan, verify_plan_approval
from optiscout.records import load_run_state
from test_batch2 import BatchCase


class PlanTests(BatchCase):
    def setUp(self):
        super().setUp()
        save(self.config_file, **self.cfg)
        self.folder = Pipeline(self.options, self.cfg).execute()

    def test_plan_approval_invalidated_on_edit_and_baseline_drift(self):
        row = plan(self.folder)
        self.assertEqual(row["candidate_id"], "C02")
        pid = row["id"]
        md = self.folder / row["md_file"]
        path = md.with_suffix(".json")
        self.assertFalse(verify_plan_approval(self.folder, pid)[0])
        approve_plan(self.folder, pid)
        self.assertTrue(verify_plan_approval(self.folder, pid)[0])
        md.write_bytes(md.read_bytes() + b"\n")
        self.assertIn("计划内容已修改", verify_plan_approval(self.folder, pid)[1])
        approve_plan(self.folder, pid)
        self.assertTrue(verify_plan_approval(self.folder, pid)[0])
        data = read(path)
        data["steps"][0] = "改动过的步骤"
        save(path, **data)
        self.assertIn("计划内容已修改", verify_plan_approval(self.folder, pid)[1])
        approve_plan(self.folder, pid)
        self.assertTrue(verify_plan_approval(self.folder, pid)[0])
        self.put("project/main.py", "print(2)")
        self.assertIn("基线已漂移", verify_plan_approval(self.folder, pid)[1])
        self.assertEqual(list_plans(self.folder)[0]["effective_status"], "stale")
        ledger = (self.folder / "plan_approvals.json").read_bytes()
        with self.assertRaisesRegex(ValueError, "基线已漂移"):
            approve_plan(self.folder, pid)
        self.assertEqual((self.folder / "plan_approvals.json").read_bytes(), ledger)
        self.assertFalse(verify_plan_approval(self.folder, pid)[0])
        with patch("optiscout.plan.git", return_value="b" * 40):
            self.assertIn("基线已漂移", verify_plan_approval(self.folder, pid)[1])

    def test_stale_evidence_cannot_be_replanned_or_approved(self):
        from optiscout.webui import run_view
        row = plan(self.folder, cfg=self.cfg)
        self.put("project/main.py", "print(123)")
        with patch.object(Backend, "call", side_effect=AssertionError("不要重派模型")):
            with self.assertRaisesRegex(ValueError, "重新侦察"):
                plan(self.folder, cfg=self.cfg)
        with self.assertRaisesRegex(ValueError, "漂移"):
            approve_plan(self.folder, row["id"])
        self.assertFalse((self.folder / "plan_approvals.json").exists())
        self.assertFalse(run_view(self.cfg, self.folder)["plans"][0]["approve_cmd"])

    def test_new_head_requires_new_plan(self):
        doc = plan(self.folder, cfg=self.cfg)
        md = self.folder / doc["md_file"]
        original = md.read_bytes()
        with patch("optiscout.plan.git", return_value="1" * 40):
            with self.assertRaisesRegex(ValueError, "漂移"):
                approve_plan(self.folder, doc["id"])
            self.assertEqual(original, md.read_bytes())
            new = plan(self.folder, cfg=self.cfg)
            self.assertNotEqual(doc["id"], new["id"])
            self.assertIn("1" * 40, (self.folder / new["md_file"]).read_text(encoding="utf8"))

    def test_old_markdown_baseline_mismatch_is_not_approved(self):
        from optiscout.plan import _digest
        doc = plan(self.folder, cfg=self.cfg)
        md = self.folder / doc["md_file"]
        md.write_text(md.read_text(encoding="utf8").replace(doc["baseline_files_digest"], "0" * 64),
                      encoding="utf8")
        doc["content_digest"] = _digest(doc, md)
        save(md.with_suffix(".json"), **doc)
        with self.assertRaisesRegex(ValueError, "基线不一致"):
            approve_plan(self.folder, doc["id"])
        self.assertFalse((self.folder / "plan_approvals.json").exists())

    def test_untrusted_approval_gpl_and_ledger(self):
        self.script["planner"].update(status="approved", approval={"decision": "approved"}, refs=[])
        doc = plan(self.folder, only="G01", cfg=self.cfg)
        self.assertIsNone(doc["approval"])
        self.assertEqual(doc["status"], "pending")
        self.assertIn("禁止照抄", doc["license_conclusion"])
        self.assertIn("只借思路，禁止照抄", "".join(doc["prohibitions"]))
        self.assertTrue(doc["refs"][0]["link_safe"])
        self.assertIn("a"*40, (self.folder / doc["md_file"]).read_text("utf8"))
        approved = approve_plan(self.folder, doc["id"])
        self.assertTrue((self.folder / "plan_approvals.json").is_file())
        self.assertEqual(len(list((self.folder / "plans").glob("*.json"))), 1)
        rejected = reject_plan(self.folder, doc["id"], "先补测试")
        self.assertEqual(rejected["approval"]["reason"], "先补测试")
        self.assertFalse(verify_plan_approval(self.folder, doc["id"])[0])
        save(self.folder / "plans" / (doc["id"] + ".json"), **approved)
        self.assertFalse(verify_plan_approval(self.folder, doc["id"])[0])

    def test_invalid_source_and_tamper_gate(self):
        path = self.folder / "candidates.json"
        data = read(path)
        data["candidates"][0]["status"] = "unverified"
        save(path, **data)
        with self.assertRaisesRegex(ValueError, "未核实"):
            plan(self.folder, only="C01")
        with self.assertRaises(ValueError):
            plan(self.folder, only="../bad")
        path = self.folder / "state.json"
        save(path, **dict(read(path), tamper_warning={"changed": ["main.py"]}))
        with self.assertRaisesRegex(ValueError, "tamper_warning"):
            plan(self.folder)

    def test_dry_run_and_path_validation(self):
        plan(self.folder, dry_run=True)
        self.assertTrue(list((self.folder / "preview/calls").glob("*planner.prompt.md")))
        self.assertFalse((self.folder / "plans").exists())
        for invalid in ("../outside", "C:/outside", ".ssh/file", "a/../../x", "/etc/x", "x:stream"):
            self.script["planner"].update(files=[invalid], allowed_scope=[invalid])
            with self.assertRaises(ValueError):
                plan(self.folder, cfg=self.cfg)
        self.script["planner"].update(files=["main.py"], allowed_scope=["main.py"], manual_acceptance=[])
        with self.assertRaisesRegex(ValueError, "人工验收"):
            plan(self.folder, cfg=self.cfg)

    def test_approval_concurrency(self):
        ids = [plan(self.folder, only=cid, cfg=self.cfg)["id"] for cid in ("C01", "C02")]
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda pid: approve_plan(self.folder, pid), ids))
        self.assertTrue(all(verify_plan_approval(self.folder, pid)[0] for pid in ids))

    def test_planner_tamper_keeps_scene(self):
        def mutate(*args, **kwargs):
            self.put("project/main.py", "left in place")
            raise ValueError("模型中断")
        with patch.object(Backend, "call", side_effect=mutate), self.assertRaisesRegex(RuntimeError, "保留现场"):
            plan(self.folder)
        self.assertTrue(read(self.folder / "state.json")["tamper_warning"])
        self.assertEqual((self.target / "main.py").read_text("utf8"), "left in place")
        self.assertFalse((self.folder / "plans").exists())

    def test_json_cli_patrol_to_plan_and_readonly_records(self):
        self.cli("patrol", self.target, "--config", self.config_file, "--offline")
        self.cfg["search"]["fixtures"]["pypi"]["tenacity"][0]["version"] = "2.0"
        partial = self.cli("patrol", self.target, "--config", self.config_file, "--offline", "--max-calls", 0, code=1)
        self.assertEqual(partial["status"], "partial")
        self.assertIn("--run-dir", partial["error"]["resume_cmd"])
        folder = Path(partial["run_dir"])
        done = self.cli("patrol", self.target, "--run-dir", folder, "--max-calls", 2)
        self.assertTrue(read(folder / "state.json")["run_options"]["offline"])
        change = done["data"]["pushed"][0]["id"]
        doc = self.cli("plan", folder, "--from-patrol", change)["data"]
        self.assertEqual(doc["patrol_change_id"], change)
        self.assertEqual(doc["refs"][0]["version"], "2.0")
        pid = doc["id"]
        self.cli("approve", pid, "--run-dir", folder)
        self.assertTrue(verify_plan_approval(folder, pid)[0])
        for args in [(pid, "--run-dir", folder, "需要调整"), (pid, "需要调整", "--run-dir", folder)]:
            result = self.cli("reject", *args)
            self.assertEqual(result["data"]["approval"]["reason"], "需要调整")
            self.cli("approve", folder, pid)
        def stamp():
            return {p: (p.stat().st_mtime_ns, p.stat().st_size) for p in self.work.rglob("*") if p.is_file()}
        before = stamp()
        bundle = load_run_state(folder)
        self.assertEqual(bundle["plans"][0]["effective_status"], "approved")
        self.assertEqual(bundle["patrol"]["changes"][0]["id"], change)
        self.assertEqual(stamp(), before)
        self.cli("dismiss", change, "--run-dir", folder, "先不做")
        with self.assertRaisesRegex(ValueError, "驳回"):
            plan(folder, from_patrol=change, cfg=self.cfg)

    def test_saved_offline_does_not_start_real_planner(self):
        self.cfg["roles"]["planner"] = "codex_exec"
        with patch.object(Backend, "call", side_effect=AssertionError("禁止启动")) as call:
            result = self.cli("plan", self.folder, "--only", "C02", code=1)
            self.assertIn("离线", result["error"]["message"])
            call.assert_not_called()

    def test_plan_rejects_unverified_patrol_ref(self):
        self.cli("patrol", self.target, "--config", self.config_file, "--offline")
        self.cfg["search"]["fixtures"]["pypi"]["tenacity"][0]["version"] = "2.0"
        folder = Path(self.cli("patrol", self.target, "--config", self.config_file, "--offline")["run_dir"])
        doc = read(folder / "patrol.json")
        doc["changes"][0]["ref"]["link_safe"] = False
        save(folder / "patrol.json", **doc)
        with self.assertRaisesRegex(ValueError, "未核实"):
            plan(folder, from_patrol="P01", cfg=self.cfg)

    def test_no_git_baseline_and_pending_edit(self):
        with patch("optiscout.plan.git", return_value=""):
            doc = plan(self.folder, cfg=self.cfg)
            self.assertIsNone(doc["baseline_head"])
            approve_plan(self.folder, doc["id"])
            self.put("project/main.py", "pass")
            self.assertIn("基线已漂移", verify_plan_approval(self.folder, doc["id"])[1])

    def test_b2_l2_reject_allowed_when_md_missing(self):
        doc = plan(self.folder, cfg=self.cfg)
        pid = doc["id"]
        (self.folder / doc["md_file"]).unlink()
        with self.assertRaisesRegex(ValueError, "缺失"):
            approve_plan(self.folder, pid)
        rejected = reject_plan(self.folder, pid, "任务书缺失仍可驳回")
        self.assertEqual(rejected["status"], "rejected")
        self.assertIsNone(rejected["content_digest"])
        self.assertEqual(rejected["approval"]["reason"], "任务书缺失仍可驳回")
        self.assertEqual(list_plans(self.folder)[0]["effective_status"], "rejected")
