"""第二次真实联调后的 U1–U8 回归测试。仅使用临时目录和 fake 后端，不联网、不调用真实模型。"""
import contextlib
import hashlib
import io
import unittest
from pathlib import Path
from unittest.mock import patch

from optiscout.backends import Backend
from optiscout.cli import error_info, main
from optiscout.common import ROOT, config, read, save
from optiscout.improve import adopt, discard, settings
from optiscout.plan import approve_plan, plan, verify_plan_approval
from optiscout.records import load_run_state, read_events
from optiscout.report import text as md_text
from optiscout.webui import run_view
from optiscout.worktree import git, head
from test_improve import ImproveCase


class Live2FixTests(ImproveCase):
    def terminal(self, *args, code=0):
        save(self.config_file, **self.cfg)
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err, \
                patch.object(Backend, "call", self.fake):
            rc = main([str(v) for v in args] + ["--config", str(self.config_file)])
        combined = out.getvalue() + err.getvalue()
        self.assertEqual(rc, code, combined)
        return out.getvalue(), err.getvalue()

    def _metric_spec(self, *, direction="max", min_delta=1.0, guards=None):
        return dict(
            command='python -c "print(open(\'score\', encoding=\'utf8\').read().strip())"',
            regex=r"([0-9.]+)",
            direction=direction,
            min_delta=min_delta,
            guards=guards if guards is not None else [],
        )

    # ---------- U1: 早停 + 仅在尚无保留改进时分叉 ----------

    def test_u1_early_stop_after_improvement_and_no_fork(self):
        self.cfg["improve"].update(max_rounds=8, stop_after=3, fork_after=2)
        self.create(
            files=["score"],
            allowed_scope=["score"],
            metric=self._metric_spec(direction="min", min_delta=1.0),
            verify_commands=['python -c "assert float(open(\'score\').read()) < 1.0"'],
        )
        # 基线 10 -> 第 1 轮降到 0.33（保留），之后 3 轮未达 1.0 门槛，应在第 4 轮早停，绝不跑第 5–8 轮
        self.edits = [{"score": v} for v in ("0.33", "0.24", "0.34", "0.27", "0.20", "0.19", "0.18", "0.17")]
        stdout, stderr = self.terminal("improve", self.folder, self.pid)
        s = read(self.wt.parent / "evidence.json")
        self.assertEqual(s["status"], "done", s["summary"])
        self.assertEqual(self.calls, ["executor"] * 4 + ["reviewer"])
        self.assertEqual(len(s["rounds"]), 5)  # 第 0 轮基线 + 1..4 轮
        self.assertTrue(all("fork" not in r for r in s["rounds"]))
        self.assertNotIn("-fork", s["branch"])
        expected_msg = "连续 3 轮没有进一步改善，已提前结束实验"
        self.assertEqual(s.get("early_stop_reason"), expected_msg)
        self.assertEqual(s["rounds"][-1].get("early_stop"), expected_msg)
        self.assertIn(expected_msg, stdout)
        self.assertEqual(stderr, "")
        events = read_events(self.folder)
        early_events = [e for e in events if e["event"] == "early_stop"]
        self.assertEqual(len(early_events), 1)
        self.assertIn(expected_msg, early_events[0]["message"])
        ev_md = (self.wt.parent / "evidence.md").read_text("utf8")
        self.assertIn("提前结束", ev_md)
        self.assertIn(expected_msg, ev_md)

    def test_u1_fork_only_when_no_improvement_yet(self):
        self.cfg["improve"].update(max_rounds=5, pivot_after=2, stop_after=2)
        self.create(
            files=["score"],
            allowed_scope=["score"],
            metric=self._metric_spec(direction="max", min_delta=2.0),
            verify_commands=[],
        )
        # 第 1、2 轮无成果 -> 第 2 轮触发换思路（不改分支名）；第 3 轮成功保留(20)；第 4、5 轮失败但已有成果不再换思路
        self.edits = [{"score": v} for v in ("10.5", "11", "20", "20.5", "20.8")]
        stdout, _ = self.terminal("improve", self.folder, self.pid)
        s = read(self.wt.parent / "evidence.json")
        self.assertEqual(s["status"], "done", s["summary"])
        self.assertIn("已提示换思路", s["rounds"][2].get("pivot", ""))
        self.assertNotIn("-fork", s["branch"])
        self.assertTrue(all("fork" not in r for r in s["rounds"]))
        self.assertNotIn("pivot", s["rounds"][4])
        self.assertNotIn("pivot", s["rounds"][5])
        self.assertIn("已提示换思路", stdout)
        self.assertIn(s["branch"], stdout)
        self.assertEqual(git(self.wt, "symbolic-ref", "--short", "HEAD"), s["branch"])

    def test_u1_stop_after_default_and_validation(self):
        default_cfg = config(str(ROOT / "config.default.json"))
        self.assertEqual(default_cfg["improve"]["stop_after"], 3)
        for bad in (0, -2, 1.5, "3", True):
            bad_cfg = {"improve": dict(default_cfg["improve"], stop_after=bad)}
            with self.assertRaisesRegex(ValueError, "stop_after"):
                settings(bad_cfg)

    # ---------- U2: 采纳后再清理保持 status="adopted"、统一文案、隐藏已删工作树路径 ----------

    def test_u2_adopt_then_discard_preserves_adopted_across_report_panel_cli(self):
        self.create(verify_commands=['python -c "print(1)"'])
        self.script["reviewer"] = {"verdict": "pass", "issues": [{"severity": "low", "message": "人工复核一次"}]}
        self.terminal("improve", self.folder, self.pid)
        ev_before = read(self.wt.parent / "evidence.json")
        wt_path = ev_before["worktree"]
        self.assertTrue(wt_path)

        adopt_out, _ = self.terminal("adopt", self.folder, self.pid, "--keep-worktree")
        self.assertEqual(head(self.target), ev_before["final_commit"])
        self.assertIn("清理工作树（不影响已合并代码）", adopt_out)
        self.assertNotIn("放弃并清理", adopt_out)
        rep_adopted = (self.folder / "report.md").read_text("utf8")
        self.assertIn("清理工作树（不影响已合并代码）", rep_adopted)
        self.assertNotIn("放弃并清理", rep_adopted)
        panel_adopted = run_view(self.cfg, self.folder)["improvements"][0]
        self.assertEqual(panel_adopted["status"], "adopted")
        self.assertFalse(panel_adopted["worktree_cleaned"])
        self.assertEqual(panel_adopted["discard_label"], "清理工作树（不影响已合并代码）")

        discard_out, _ = self.terminal("discard", self.folder, self.pid)
        self.assertFalse(self.wt.exists())
        self.assertEqual(head(self.target), ev_before["final_commit"])
        expected_summary = "已采纳并快进合并到 main（未推送），独立工作树和分支已清理"

        ev_after = read(self.wt.parent / "evidence.json")
        self.assertEqual(ev_after["status"], "adopted")
        self.assertTrue(ev_after["worktree_cleaned"])
        self.assertEqual(ev_after["worktree"], "")
        self.assertEqual(ev_after["discard_cmd"], "")
        self.assertEqual(ev_after["summary"], expected_summary)

        # 终端、报告、证据、面板接口四处一致且都不再列出已删除的工作树路径
        self.assertIn(expected_summary, discard_out)
        self.assertNotIn(wt_path, discard_out)

        ev_md = (self.wt.parent / "evidence.md").read_text("utf8")
        self.assertIn(expected_summary, ev_md)
        self.assertIn("工作树状态　已清理", ev_md)
        self.assertNotIn(wt_path, ev_md)

        rep_md = (self.folder / "report.md").read_text("utf8")
        self.assertIn(expected_summary, rep_md)
        self.assertNotIn(wt_path, rep_md)
        self.assertNotIn("- 工作树　", rep_md)

        panel_after = run_view(self.cfg, self.folder)
        imp = panel_after["improvements"][0]
        self.assertEqual(imp["status"], "adopted")
        self.assertTrue(imp["worktree_cleaned"])
        self.assertEqual(imp["worktree"], "")
        self.assertEqual(imp["summary"], expected_summary)
        self.assertEqual(imp["discard_cmd"], "")
        self.assertNotIn(wt_path, panel_after["report"]["markdown"])

        events = read_events(self.folder)
        self.assertEqual(events[-1]["event"], "worktree_cleaned")
        self.assertEqual(events[-1]["data"]["status"], "adopted")

    def test_u2_discard_without_adopt_hides_deleted_worktree(self):
        self.create(verify_commands=[])
        s = self.execute()
        wt_path = s["worktree"]
        discard(self.folder, self.pid)
        ev = read(self.wt.parent / "evidence.json")
        self.assertEqual(ev["status"], "discarded")
        self.assertTrue(ev["worktree_cleaned"])
        self.assertEqual(ev["worktree"], "")
        self.assertNotIn(wt_path, (self.wt.parent / "evidence.md").read_text("utf8"))
        self.assertNotIn(wt_path, (self.folder / "report.md").read_text("utf8"))
        self.assertEqual(run_view(self.cfg, self.folder)["improvements"][0]["worktree"], "")

    # ---------- U3: 精简人工验收提示词 & 仅在 improve 完成时打印审查意见与人工验收 ----------

    def test_u3_cli_only_prints_review_and_acceptance_on_improve_done(self):
        self.create(
            verify_commands=['python -c "print(1)"'],
            manual_acceptance=["确认入口输出格式与既有调用方一致"],
        )
        self.script["reviewer"] = {"verdict": "pass", "issues": [{"severity": "low", "message": "建议跑一次入口冒烟"}]}
        imp_out, _ = self.terminal("improve", self.folder, self.pid)
        self.assertIn("低 建议跑一次入口冒烟", imp_out)
        self.assertIn("人工验收：", imp_out)
        self.assertIn("确认入口输出格式与既有调用方一致", imp_out)

        adopt_out, _ = self.terminal("adopt", self.folder, self.pid, "--keep-worktree")
        adopt_lines = [line for line in adopt_out.splitlines() if line.strip()]
        self.assertLessEqual(len(adopt_lines), 2)
        self.assertNotIn("建议跑一次入口冒烟", adopt_out)
        self.assertNotIn("人工验收", adopt_out)

        discard_out, _ = self.terminal("discard", self.folder, self.pid)
        discard_lines = [line for line in discard_out.splitlines() if line.strip()]
        self.assertLessEqual(len(discard_lines), 2)
        self.assertNotIn("建议跑一次入口冒烟", discard_out)
        self.assertNotIn("人工验收", discard_out)

    def test_u3_partial_improve_omits_manual_acceptance(self):
        self.create(manual_acceptance=["仅应在完成时显示的人工验收项"])
        out, _ = self.terminal("improve", self.folder, self.pid, "--max-calls", "0", code=1)
        self.assertNotIn("人工验收：", out)
        self.assertNotIn("仅应在完成时显示的人工验收项", out)

    def test_u3_planner_prompt_rules(self):
        planner_md = (ROOT / "prompts" / "planner.md").read_text("utf8")
        self.assertIn("最多 3 条", planner_md)
        self.assertIn("每条一句话", planner_md)
        self.assertIn("command_notes", planner_md)

    # ---------- U4: 重复 adopt / 已知状态提示不附通用建议 ----------

    def test_u4_known_state_errors_omit_generic_hint(self):
        # 保留候选引用的 main.py，供后续在同一份报告上另建计划。
        self.create(files=["other.txt"], allowed_scope=["other.txt"], verify_commands=[])
        self.edits = [{"other.txt": "updated\n"}]
        self.execute()
        adopt(self.folder, self.pid)

        # 重复 adopt（未清理）
        _, err1 = self.terminal("adopt", self.folder, self.pid, code=1)
        self.assertIn("本次改进已采纳", err1)
        self.assertNotIn("建议：", err1)
        self.assertNotIn("请核对配置和目录状态", err1)
        self.assertNotIn("续跑命令", err1)

        # 清理后再重复 adopt 与重复 discard，以及再次 improve（因已合并前进，触发基线漂移自带指引）
        discard(self.folder, self.pid)
        for action, expect in (("adopt", "已采纳"), ("discard", "已清理"), ("improve", "基线已漂移")):
            _, err = self.terminal(action, self.folder, self.pid, code=1)
            self.assertIn(expect, err)
            self.assertNotIn("建议：", err)
            self.assertNotIn("请核对配置和目录状态", err)

        # 未采纳而 discard（基线未变）后再 improve -> 命中“该计划已停止”，同样不附通用建议
        self.create(verify_commands=[])
        self.execute(max_calls=0)
        discard(self.folder, self.pid)
        _, err_stopped = self.terminal("improve", self.folder, self.pid, code=1)
        self.assertIn("该计划已停止", err_stopped)
        self.assertNotIn("建议：", err_stopped)
        self.assertNotIn("请核对配置和目录状态", err_stopped)

        # 普通错误无续跑命令时，不再谎称“上方续跑命令”
        plain_err = error_info(ValueError("参数非法"), command="approve")
        self.assertNotIn("上方续跑命令", plain_err["hint"])

    # ---------- U5: 最终验证与审查前整理为单个干净提交，不削弱证据绑定 ----------

    def test_u5_squash_single_commit_before_verify_and_review(self):
        plan_title = "使用字典加速保序去重"
        self.cfg["improve"].update(max_rounds=2, stop_after=3)
        self.create(
            title=plan_title,
            files=["score", "main.py"],
            allowed_scope=["score", "main.py"],
            metric=self._metric_spec(direction="max", min_delta=1.0),
            verify_commands=['python -c "assert open(\'score\').read().strip() == \'15\'"'],
        )
        self.edits = [{"score": "12", "main.py": "v1\n"}, {"score": "15", "main.py": "v2\n"}]
        reviewed = {}
        original_fake = self.fake

        def spy_fake(backend, message, **kw):
            if kw["role"] == "reviewer":
                reviewed["head"] = head(self.wt)
                reviewed["subject"] = git(self.wt, "log", "-1", "--format=%s")
                reviewed["commits"] = git(self.wt, "log", "--format=%s", self.base + "..HEAD").splitlines()
                reviewed["tree"] = git(self.wt, "rev-parse", "HEAD^{tree}")
            return original_fake(backend, message, **kw)

        self.fake = spy_fake
        s = self.execute()
        expected_subject = f"optiscout: {plan_title}（计划 {self.pid}）"

        # 审查员看到的就是整理后的唯一最终提交
        self.assertEqual(reviewed["commits"], [expected_subject])
        self.assertEqual(reviewed["subject"], expected_subject)
        self.assertEqual(reviewed["head"], s["final_commit"])

        # 树对象和 diff_sha256 与最后保留实验提交严格一致
        last_kept_commit = s["rounds"][2]["commit"]
        self.assertEqual(git(self.wt, "rev-parse", s["final_commit"] + "^{tree}"),
                         git(self.wt, "rev-parse", last_kept_commit + "^{tree}"))
        expected_diff_sha = hashlib.sha256(git(self.wt, "diff", self.base, s["final_commit"], raw=True)).hexdigest()
        self.assertEqual(s["diff_sha256"], expected_diff_sha)

        # 所有最终验证命令都绑定在这个整理后的提交上
        verify_checks = [c for c in s["checks"] if c["kind"] == "verify"]
        self.assertEqual(len(verify_checks), 1)
        self.assertEqual(verify_checks[0]["commit"], s["final_commit"])

        # 采纳后用户主分支上恰好只增加 1 个标题清晰的提交
        adopt(self.folder, self.pid)
        main_commits = self.repo("log", "--format=%s", self.base + "..HEAD").splitlines()
        self.assertEqual(main_commits, [expected_subject])
        self.assertEqual(head(self.target), s["final_commit"])

    def test_u5_squash_idempotent_on_verify_interrupt_resume(self):
        self.create(
            title="幂等整理测试",
            verify_commands=['python -c "print(1)"', 'python -c "print(2)"'],
        )
        seen_first_commit = []

        def interrupt_once(row):
            if row["event"] == "check_done" and not seen_first_commit:
                seen_first_commit.append(read(self.wt.parent / "evidence.json")["final_commit"])
                raise KeyboardInterrupt

        partial = self.execute(on_event=interrupt_once)
        self.assertEqual(partial["status"], "partial")
        self.assertEqual(len(partial["checks"]), 1)
        final = self.execute()
        self.assertEqual(final["status"], "done", final["summary"])
        self.assertEqual(final["final_commit"], partial["final_commit"])
        self.assertEqual([c["summary"] for c in final["checks"]], ["1", "2"])
        self.assertEqual(len(git(self.wt, "log", "--format=%s", self.base + "..HEAD").splitlines()), 1)
        adopt(self.folder, self.pid)

    # ---------- U6: Markdown 层面转义，避免 HTML 实体同时防 HTML/引用注入 ----------

    def test_u6_markdown_escaping_no_html_entities_and_xss_safe(self):
        self.assertEqual(md_text('requires-python = ">=3.7"'), 'requires-python = ">=3.7"')
        self.assertEqual(md_text("A & B"), "A & B")
        self.assertNotIn("&gt;", md_text('requires-python = ">=3.7"'))
        self.assertNotIn("&lt;", md_text("x < 10"))
        self.assertNotIn("&amp;", md_text("A & B"))
        self.assertEqual(md_text("<script>alert(1)</script>"), r"\<script>alert(1)\</script>")
        self.assertEqual(md_text("</details>"), r"\</details>")
        self.assertEqual(md_text("> quoted"), r"\> quoted")

        self.create(verify_commands=['python -c "assert (3, 12) >= (3, 7)"'])
        self.script["reviewer"] = {
            "verdict": "pass",
            "issues": [{"severity": "low", "message": '建议补充 requires-python = ">=3.7" 且防 <script> 注入'}],
        }
        self.execute()
        ev_md = (self.wt.parent / "evidence.md").read_text("utf8")
        rep_md = (self.folder / "report.md").read_text("utf8")
        for doc_text in (ev_md, rep_md):
            self.assertIn('requires-python = ">=3.7"', doc_text)
            self.assertIn(r"\<script>", doc_text)
            self.assertNotIn("&gt;", doc_text)
            self.assertNotIn("&lt;", doc_text)
            self.assertNotIn("&amp;", doc_text)

    # ---------- U7: 终端与证据始终给出当前真实分支名 ----------

    def test_u7_terminal_and_evidence_report_real_branch(self):
        self.create(verify_commands=['python -c "print(1)"'])
        stdout, _ = self.terminal("improve", self.folder, self.pid)
        s = read(self.wt.parent / "evidence.json")
        real_branch = git(self.wt, "symbolic-ref", "--short", "HEAD")
        self.assertEqual(s["branch"], real_branch)
        self.assertNotIn("-fork", real_branch)
        self.assertIn(f"分支 {real_branch}", stdout)
        self.assertIn(f"- 分支　{real_branch}", (self.wt.parent / "evidence.md").read_text("utf8"))

    # ---------- U8: command_notes 生成、展示、内容摘要防篡改与旧计划兼容 ----------

    def test_u8_command_notes_display_digest_binding_and_validation(self):
        metric_cmd = 'python -B -S -c "import sys; print(12 if sys.version_info >= (3, 7) else 0)"'
        guard_cmd = 'python -B -S -c "import sys; assert sys.version_info >= (3, 7)"'
        verify_cmd1 = 'python -B -S -c "import ast; ast.parse(open(\'main.py\', encoding=\'utf-8\').read())"'
        verify_cmd2 = 'python -B -S -c "x = [1, 2]; assert len(x) >= 2"'
        notes = {
            "metric": "输出当前 Python 版本满足要求时的基线得分",
            "guards": ["确认当前运行环境为 Python 3.7 及以上"],
            "verify_commands": ["检查 main.py 语法是否正确", "确认示例断言逻辑通过"],
        }
        doc = self.create(
            approve=False,
            files=["main.py"],
            allowed_scope=["main.py"],
            metric=dict(command=metric_cmd, regex=r"(\d+)", direction="max", min_delta=1, guards=[guard_cmd]),
            verify_commands=[verify_cmd1, verify_cmd2],
            command_notes=notes,
        )
        # 1) 计划 md 按“说明 + 原样完整命令”展示（无反斜杠破坏，无 HTML 实体）
        plan_md = (self.folder / doc["md_file"]).read_text("utf8")
        for note_text in (notes["metric"], *notes["guards"], *notes["verify_commands"]):
            self.assertIn(note_text, plan_md)
        for raw_cmd in (metric_cmd, guard_cmd, verify_cmd1, verify_cmd2):
            self.assertIn(raw_cmd, plan_md)
        self.assertNotIn("&gt;", plan_md)

        # 2) approve 终端按“说明 + 完整原始命令”展示
        approve_out, _ = self.terminal("approve", self.folder, self.pid)
        for note_text in (notes["metric"], *notes["guards"], *notes["verify_commands"]):
            self.assertIn(note_text, approve_out)
        for raw_cmd in (metric_cmd, guard_cmd, verify_cmd1, verify_cmd2):
            self.assertIn(raw_cmd, approve_out)

        # 3) 面板接口透出 command_notes
        panel_plan = run_view(self.cfg, self.folder)["plans"][0]
        self.assertEqual(panel_plan["command_notes"], notes)

        # 4) 篡改 command_notes 会使审批摘要立即失效
        self.assertTrue(verify_plan_approval(self.folder, self.pid)[0])
        plan_path = self.folder / "plans" / (self.pid + ".json")
        tampered = read(plan_path)
        tampered["command_notes"]["verify_commands"][0] = "被篡改的说明"
        save(plan_path, **tampered)
        ok, reason = verify_plan_approval(self.folder, self.pid)
        self.assertFalse(ok)
        self.assertIn("计划内容已修改", reason)

        # 5) 数量不匹配、多余键、控制符、无 metric 填 metric 说明均被拒绝
        for bad_notes in (
            {"verify_commands": ["只有一条"]},
            {"verify_commands": ["a", "b"], "guards": []},
            {"verify_commands": ["a", "b"], "unknown": "x"},
            {"verify_commands": ["带换行\n说明", "b"]},
        ):
            self.script["planner"].update(
                verify_commands=[verify_cmd1, verify_cmd2],
                metric=dict(command=metric_cmd, regex=r"(\d+)", direction="max", guards=[guard_cmd]),
                command_notes=bad_notes,
            )
            with self.assertRaises(ValueError):
                plan(self.folder, cfg=self.cfg)

    def test_u8_legacy_plan_without_command_notes_works(self):
        verify_cmd = 'python -c "assert 2 >= 1"'
        doc = self.create(approve=False, verify_commands=[verify_cmd])
        self.assertNotIn("command_notes", doc)
        approve_out, _ = self.terminal("approve", self.folder, self.pid)
        self.assertIn(verify_cmd, approve_out)
        self.assertEqual(run_view(self.cfg, self.folder)["plans"][0]["command_notes"], {})
        s = self.execute()
        self.assertEqual(s["status"], "done", s["summary"])
        adopt(self.folder, self.pid)
        self.assertEqual(load_run_state(self.folder)["improvements"][0]["status"], "adopted")


if __name__ == "__main__":
    unittest.main()
