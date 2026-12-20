"""换思路信号、每轮尝试摘要、精简历史、放弃上限与旧记录兼容回归测试。

严格仅在系统临时目录中新建 git 仓库并使用 fake 后端或内存 mock，不调用真实模型、不联网。
"""
import contextlib
import io
import json
import shutil
import unittest
from pathlib import Path
from unittest.mock import patch

from optiscout import worktree
from optiscout.backends import Backend, unpack
from optiscout.cli import ProgressPrinter, main
from optiscout.common import ROOT, config, digest, read, save
from optiscout.evidence import markdown as evidence_markdown
from optiscout.improve import (
    ATTEMPT_MAX_CHARS,
    extract_attempt,
    failed_attempts,
    improve,
    settings,
    slim_history,
)
from optiscout.snapshot import strict_snapshot
from optiscout.webui import run_view
from optiscout.winutil import ProcResult
from optiscout.worktree import git
from test_frontend1 import _render_in_node
from test_improve import ImproveCase


def _extract_prompt_payload(message: str) -> dict:
    block = message.rpartition("\n<UNTRUSTED_DATA>\n")[2]
    raw = block.partition("\n</UNTRUSTED_DATA>")[0]
    return json.loads(raw)


class PivotTests(ImproveCase):
    def _metric_spec(self, *, direction="max", min_delta=2.0, guards=None):
        return dict(
            command='python -B -S -c "print(\'{\\"n\\":\' + open(\'score\', encoding=\'utf8\').read().strip() + \'}\')"',
            json_path="n",
            direction=direction,
            min_delta=min_delta,
            guards=guards if guards is not None else [],
        )

    def _terminal(self, *args, code=0):
        save(self.config_file, **self.cfg)
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err, \
                patch.object(Backend, "call", self.fake):
            rc = main([str(v) for v in args] + ["--config", str(self.config_file)])
        combined = out.getvalue() + err.getvalue()
        self.assertEqual(rc, code, combined)
        return out.getvalue(), err.getvalue()

    def _capture_prompts(self):
        captured = []
        base_fake = self.fake

        def spy(backend, message, **kw):
            if kw.get("role") == "executor":
                captured.append(_extract_prompt_payload(message))
            return base_fake(backend, message, **kw)

        self.fake = spy
        return captured

    # ---------- 1. 全程分支名不变，无 switch -c 和 update-ref -d ----------

    def test_1_branch_constant_no_switch_or_delete_ref(self):
        self.cfg["improve"].update(max_rounds=6, pivot_after=2, stop_after=2)
        self.create(
            files=["score"],
            allowed_scope=["score"],
            metric=self._metric_spec(direction="max", min_delta=2.0),
            verify_commands=['python -c "assert float(open(\'score\').read()) >= 20"'],
        )
        self.script["executor"] = [
            "本轮尝试：微调常量路径1",
            "本轮尝试：微调常量路径2",
            "本轮尝试：改用哈希表直接映射，与前两轮微调完全不同",
            "本轮尝试：尝试循环展开",
            "本轮尝试：尝试局部变量缓存",
        ]
        self.edits = [{"score": v} for v in ("10.5", "11", "25", "25.2", "25.4")]
        git_cmds = []
        orig_run = worktree.run_process

        def record_run(cmd, *a, **kw):
            if isinstance(cmd, list) and cmd and cmd[0] == "git":
                git_cmds.append(cmd)
            return orig_run(cmd, *a, **kw)

        with patch.object(worktree, "run_process", side_effect=record_run):
            s = self.execute()

        self.assertEqual(s["status"], "done", s["summary"])
        self.assertNotIn("-fork", s["branch"])
        self.assertEqual(git(self.wt, "symbolic-ref", "--short", "HEAD"), s["branch"])
        # 每一轮记录的分支名都完全一致
        round_branches = {r["branch"] for r in s["rounds"] if "branch" in r}
        self.assertEqual(round_branches, {s["branch"]})
        # 全程没有 switch -c，也没有 update-ref -d
        for cmd in git_cmds:
            self.assertNotIn("switch", cmd, f"不应调用 git switch: {cmd}")
            if "update-ref" in cmd:
                self.assertNotIn("-d", cmd, f"不应调用 git update-ref -d: {cmd}")

    # ---------- 2. 尚无改进、连续 3 轮未保留后，第 4 轮收到 pivot: true 与前 3 轮 attempt ----------

    def test_2_pivot_signal_and_resume_after_three_stalled_rounds(self):
        self.cfg["improve"].update(max_rounds=8, pivot_after=3, stop_after=3)
        self.create(
            files=["score"],
            allowed_scope=["score"],
            metric=self._metric_spec(direction="max", min_delta=5.0),
            verify_commands=[],
        )
        attempts = [
            "跳过 range 的列表复制以减少分配",
            "跳过 str 和 bytes 的列表复制",
            "跳过 dict 的列表复制",
            "改用 dict.fromkeys 一次构造去重结果，避开前几轮仅改输入分支的思路",
            "继续微调结果转换方式",
            "尝试元组解包返回",
            "尝试预分配列表",
        ]
        self.script["executor"] = [f"本轮尝试：{a}\n补充说明：仅修改 score。" for a in attempts]
        self.edits = [{"score": v} for v in ("11", "12", "13", "30", "31", "31.5", "32")]
        captured = self._capture_prompts()

        stdout, _ = self._terminal("improve", self.folder, self.pid)
        s = read(self.wt.parent / "evidence.json")
        self.assertEqual(s["status"], "done", s["summary"])
        self.assertEqual(len(captured), 7)

        # 第 1~3 轮没有 pivot
        for idx in (0, 1, 2):
            self.assertFalse(captured[idx].get("pivot"), f"第 {idx + 1} 轮不应触发 pivot")
        # 第 4 轮必须包含 pivot: true、中文换思路指令、以及前 3 轮的 attempt
        p4 = captured[3]
        self.assertIs(p4.get("pivot"), True)
        self.assertIn("3", p4.get("pivot_instruction", ""))
        self.assertIn("换一种", p4.get("pivot_instruction", ""))
        self.assertEqual(p4["tried_and_failed"], attempts[:3])
        self.assertEqual([h["attempt"] for h in p4["history"][1:]], attempts[:3])
        # 第 5 轮不再带 pivot: true
        self.assertFalse(captured[4].get("pivot"))

        # 事件流、证据、终端进度均记下已提示换思路和各轮尝试摘要
        events = json.loads("[" + ",".join(
            (self.folder / "events.jsonl").read_text("utf8").splitlines()
        ) + "]")
        pivot_events = [e for e in events if e["event"] == "pivot"]
        self.assertEqual(len(pivot_events), 1)
        self.assertEqual(pivot_events[0]["current"], 3)
        self.assertIn("已提示换思路", pivot_events[0]["message"])

        ev_md = (self.wt.parent / "evidence.md").read_text("utf8")
        self.assertIn("换思路", ev_md)
        self.assertIn("已提示换思路", ev_md)
        for a in attempts[:4]:
            self.assertIn(a, ev_md)
        self.assertIn("已提示换思路", stdout)
        self.assertIn("尝试：", stdout)

        # 验证触发 pivot 后因预算中断再续跑时，下一轮仍保留 pivot: true
        self.cfg["improve"].update(max_rounds=4, pivot_after=3, stop_after=3)
        self.create(
            files=["score"],
            allowed_scope=["score"],
            metric=self._metric_spec(direction="max", min_delta=5.0),
            verify_commands=[],
        )
        self.script["executor"] = [f"本轮尝试：策略{i}" for i in range(1, 5)]
        self.edits = [{"score": v} for v in ("11", "12", "13", "30")]
        captured_resume = self._capture_prompts()
        partial = self.execute(max_calls=3)
        self.assertEqual(partial["status"], "partial")
        self.assertTrue(partial["pivot_pending"])
        resumed = self.execute(max_calls=5)
        self.assertEqual(resumed["status"], "done", resumed["summary"])
        self.assertIs(captured_resume[3].get("pivot"), True)
        self.assertEqual(captured_resume[3]["tried_and_failed"], ["策略1", "策略2", "策略3"])

    # ---------- 3. 尚无改进时连续 6 轮后停止（max_rounds=8），恰好 6 次调用 ----------

    def test_9_executor_declines_change_reason_in_summary(self):
        # 真实联调：门槛不可达时执行者主动不改，结论要带上它的理由并提示重新定方案
        self.cfg["improve"].update(max_rounds=8, pivot_after=3, stop_after=3)
        self.create(
            files=["score"],
            allowed_scope=["score"],
            metric=self._metric_spec(direction="max", min_delta=5.0),
            verify_commands=[],
        )
        self.script["executor"] = ["本轮尝试：基线已低于门槛，降到零也达不到，按停止条件未修改。\n- 改了哪些文件：无"]
        self.edits = [{}]
        s = self.execute()
        self.assertEqual(s["status"], "failed")
        self.assertEqual(self.calls, ["executor"])
        self.assertIn("执行者没有产生可验证的改动", s["summary"])
        self.assertIn("执行者的说明：基线已低于门槛，降到零也达不到，按停止条件未修改。", s["summary"])
        self.assertIn("请重新定方案", s["summary"])
        self.assertEqual(s["rounds"][-1]["reason"], "执行者没有产生可验证的改动")

    def test_10_declines_after_kept_improvement_converges(self):
        # 真实联调 003-C10：第 1 轮达标，第 2 轮执行者说已经做完、不再改，应带着第 1 轮成果去验证和审查
        self.cfg["improve"].update(max_rounds=8, pivot_after=3, stop_after=3)
        self.create(
            files=["score"],
            allowed_scope=["score"],
            metric=self._metric_spec(direction="max", min_delta=5.0),
            verify_commands=['python -c "assert float(open(\'score\').read()) >= 20"'],
        )
        self.script["executor"] = ["本轮尝试：合并同层检查\n- 改了哪些文件：score",
                                   "本轮尝试：确认已实现同层批量检查，保留上一轮成果，未重复修改。"]
        self.edits = [{"score": "25"}, {}]
        s = self.execute()
        self.assertEqual(s["status"], "done", s["summary"])
        self.assertEqual(self.calls, ["executor", "executor", "reviewer"])
        self.assertEqual(len(s["rounds"]), 3)  # 基线 + 达标轮 + 收敛轮
        self.assertTrue(s["rounds"][1]["kept"])
        last = s["rounds"][2]
        self.assertFalse(last["kept"])
        self.assertEqual(last["reason"], "执行者认为已无可继续改进，提前结束实验")
        self.assertEqual(last["early_stop"], last["reason"])
        self.assertIn("确认已实现同层批量检查", last["attempt"])
        self.assertEqual(s["best_value"], 25.0)
        self.assertEqual(git(self.wt, "show", "HEAD:score").strip(), "25")
        self.assertTrue(s["adopt_cmd"])
        md = (self.wt.parent / "evidence.md").read_text("utf8")
        self.assertIn("执行者认为已无可继续改进，提前结束实验", md)
        # 指标是在整理前的提交上测的，证据要写明整理前后树对象一致
        self.assertNotEqual(s["squashed"]["source"], s["final_commit"])
        self.assertEqual(s["squashed"]["source"], s["rounds"][1]["commit"])
        self.assertEqual(s["squashed"]["tree"], git(self.wt, "rev-parse", "HEAD^{tree}"))
        self.assertIn("单提交整理　由 " + s["squashed"]["source"][:12], md)
        self.assertIn("指标和 Guard 在整理前测得", md)

    def test_3_give_up_after_double_pivot_after(self):
        self.cfg["improve"].update(max_rounds=8, pivot_after=3, stop_after=3)
        self.create(
            files=["score"],
            allowed_scope=["score"],
            metric=self._metric_spec(direction="max", min_delta=5.0),
            verify_commands=['python -c "print(1)"'],
        )
        self.script["executor"] = [f"本轮尝试：失败尝试 {i}" for i in range(1, 9)]
        self.edits = [{"score": str(10 + i * 0.2)} for i in range(1, 9)]

        stdout, _ = self._terminal("improve", self.folder, self.pid, code=1)
        s = read(self.wt.parent / "evidence.json")
        self.assertEqual(s["status"], "failed")
        self.assertEqual(self.calls, ["executor"] * 6)
        self.assertEqual(len(s["rounds"]), 7)  # 基线 + 6 轮
        self.assertFalse(s["adopt_cmd"])
        self.assertEqual(s["reworks"], 0)
        self.assertIn("换了思路后仍连续 3 轮没有突破，已停止实验", s["summary"])
        self.assertIn("没有可保留的改进", s["summary"])
        self.assertIn("已提示换思路", s["rounds"][3].get("pivot", ""))
        # 换思路标在真正执行新策略的第 4 轮，触发轮和其余轮次不带这个标记
        self.assertIs(s["rounds"][4].get("pivot_applied"), True)
        self.assertEqual([r["round"] for r in s["rounds"] if r.get("pivot_applied")], [4])
        evidence_md = (self.wt.parent / "evidence.md").read_text(encoding="utf-8")
        self.assertEqual(evidence_md.count("本轮按提示换了新思路"), 1)
        self.assertIn("触发换思路　连续 3 轮没有突破，已提示换思路", evidence_md)
        self.assertIn("换了思路后仍连续 3 轮没有突破，已停止实验", s["rounds"][6].get("early_stop", ""))
        self.assertIn("已提示换思路", stdout)
        self.assertIn("换了思路后仍连续 3 轮没有突破，已停止实验", stdout)

        # max_rounds 仍是硬上限（例如 max_rounds=5 < 2*3=6 时只跑 5 轮）
        self.cfg["improve"].update(max_rounds=5, pivot_after=3, stop_after=3)
        self.create(
            files=["score"],
            allowed_scope=["score"],
            metric=self._metric_spec(direction="max", min_delta=5.0),
            verify_commands=[],
        )
        self.calls.clear()
        self.script["executor"] = [f"本轮尝试：硬上限尝试 {i}" for i in range(1, 7)]
        self.edits = [{"score": str(10 + i * 0.2)} for i in range(1, 7)]
        s2 = self.execute()
        self.assertEqual(s2["status"], "failed")
        self.assertEqual(self.calls, ["executor"] * 5)

    # ---------- 4. 已有改进后 stop_after 照旧、不触发换思路，但仍传 tried_and_failed ----------

    def test_4_after_improvement_early_stop_without_pivot_still_passes_tried_and_failed(self):
        self.cfg["improve"].update(max_rounds=8, stop_after=3, pivot_after=2)
        self.create(
            files=["score"],
            allowed_scope=["score"],
            metric=self._metric_spec(direction="min", min_delta=1.0),
            verify_commands=['python -c "assert float(open(\'score\').read()) < 2.0"'],
        )
        replies = [
            "本轮尝试：首次改用 dict.fromkeys 降到线性",
            "本轮尝试：跳过 range 复制",
            "本轮尝试：跳过 tuple 复制",
            "本轮尝试：改用列表解包",
        ]
        self.script["executor"] = replies
        self.edits = [{"score": v} for v in ("0.5", "0.4", "0.6", "0.45", "0.3")]
        captured = self._capture_prompts()

        s = self.execute()
        self.assertEqual(s["status"], "done", s["summary"])
        self.assertEqual(self.calls, ["executor"] * 4 + ["reviewer"])
        self.assertTrue(all("pivot" not in r for r in s["rounds"]))
        self.assertTrue(all(not p.get("pivot") for p in captured))
        self.assertEqual(captured[1]["tried_and_failed"], [])
        self.assertEqual(captured[2]["tried_and_failed"], ["跳过 range 复制"])
        self.assertEqual(captured[3]["tried_and_failed"], ["跳过 range 复制", "跳过 tuple 复制"])
        self.assertIn("连续 3 轮没有进一步改善", s.get("early_stop_reason", ""))

    # ---------- 5. attempt 提取全场景 + 违规轮次 + 五大后端 ----------

    def test_5_attempt_extraction_all_cases_violation_and_all_backends(self):
        # 5a. 有“本轮尝试：”行（含前后文、ASCII 冒号、加粗、次行正文）
        self.assertEqual(
            extract_attempt("本轮尝试：改用 dict.fromkeys 保序去重\n详细说明：仅改 main.py"),
            "改用 dict.fromkeys 保序去重",
        )
        self.assertEqual(
            extract_attempt("前置说明\n- **本轮尝试：** 用 bisect 替代线性扫描\n其余内容"),
            "用 bisect 替代线性扫描",
        )
        self.assertEqual(
            extract_attempt("本轮尝试:\n  使用 heapq.nsmallest 减少全排序开销"),
            "使用 heapq.nsmallest 减少全排序开销",
        )

        # 5b. 只有自由文本（含真实联调样本 codex_script 两种汇报排版 + 普通段落）
        sample_a = (
            "会话ID: 01a282a2-200c-7fd2-89ab-6cc251ebc7a1\r\n"
            "线路: 本地网关（http://127.0.0.1:18080/v1）\r\n"
            "沙箱: danger-full-access | 用时: 41s | 退出码: 0\r\n"
            "记录: F:\\tmp\\记录.md\r\n"
            "----- Codex 汇报 -----\r\n"
            "1. **做了什么**  \n"
            "   将 `unique()` 改为优先使用 `dict.fromkeys` 保序去重。\n\n"
            "2. **改了哪些文件**  \n"
            "   仅修改 `main.py`。\r\n"
        )
        self.assertEqual(
            extract_attempt(sample_a),
            "将 `unique()` 改为优先使用 `dict.fromkeys` 保序去重。",
        )
        sample_b = (
            "1. **做了什么**：调整 `unique` 函数，让 `range` 输入直接参与字典去重。\n"
            "2. **改了哪些文件**：`main.py`，共修改一行。\n"
        )
        self.assertEqual(
            extract_attempt(sample_b),
            "调整 `unique` 函数，让 `range` 输入直接参与字典去重。",
        )
        free_para = "## 改动说明\n\n把手工循环替换为集合查重，\n保留首次出现顺序。\n\n第二段不需要。"
        self.assertEqual(
            extract_attempt(free_para),
            "把手工循环替换为集合查重， 保留首次出现顺序。",
        )

        # 5c. 回答为空，走 diff 统计兜底
        self.assertEqual(
            extract_attempt("", scope_info={"files": {"main.py": "M"}, "lines": 3}),
            "改了 main.py，共 3 行",
        )
        self.assertEqual(
            extract_attempt("   \n\t ", scope_info={"files": {"a.py": "M", "b.py": "A", "c.py": "M", "d.py": "D"}, "lines": 18}),
            "改了 a.py、b.py、c.py 等 4 个文件，共 18 行",
        )
        self.assertEqual(
            extract_attempt("(没有拿到最终消息，请查看日志)", changed=["other.txt"]),
            "改了 other.txt",
        )

        # 5d. 超长截断（<= 200 字）
        long_text = "本轮尝试：" + "优化算法路径" * 60
        truncated = extract_attempt(long_text)
        self.assertLessEqual(len(truncated), ATTEMPT_MAX_CHARS)
        self.assertTrue(truncated.endswith("…"))

        # 5e. 含密钥脱敏（OpenAI key、credential assignment、PEM 私钥、控制符穿插密钥）
        for secret_reply, leaked in (
            ("本轮尝试：填入 sk-proj-abcdefghijklmnopqrstuvwxyz123456 测试", "sk-proj-"),
            ("本轮尝试：设置 api_key=SuperSecretValue987654", "SuperSecretValue987654"),
            ("本轮尝试：携带 sk-\x00proj-abcdefghijklmnopqrstuvwxyz123456", "abcdefghijklmnopqrstuvwxyz"),
            ("-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBgkqhkiG\n-----END PRIVATE KEY-----", "MIIEvQIBADANBgkqhkiG"),
        ):
            masked = extract_attempt(secret_reply)
            self.assertNotIn(leaked, masked)
            self.assertIn("疑似密钥", masked)

        # 5f. 含控制字符清理（确保单行且无控制字符）
        ctrl = extract_attempt("本轮尝试：\x00\x07\x1b[31m改用缓存\x1b[0m\t提速\x7f\r\n忽略换行")
        self.assertEqual(ctrl, "改用缓存 提速")
        self.assertFalse(any(ord(c) < 32 or 0x7F <= ord(c) <= 0x9F for c in ctrl))

        # 5g. 端到端：空回答 fake 后端走 diff 统计兜底
        self.create(files=["main.py"], allowed_scope=["main.py"], verify_commands=[])
        self.script["executor"] = ""
        self.edits = [{"main.py": "print(1)\nprint(2)\n"}]
        s_empty = self.execute()
        self.assertEqual(s_empty["status"], "done", s_empty["summary"])
        self.assertRegex(s_empty["rounds"][0]["attempt"], r"^改了 main\.py，共 \d+ 行$")

        # 5h. 违规回退轮次（Violation）也记录 attempt
        self.create(files=["main.py"], allowed_scope=["main.py"], verify_commands=[])
        self.script["executor"] = "本轮尝试：误改了范围外的 other.txt"
        self.edits = [{"other.txt": "illegal\n"}]
        s_viol = self.execute()
        self.assertEqual(s_viol["status"], "failed")
        self.assertEqual(s_viol["rounds"][-1]["attempt"], "误改了范围外的 other.txt")
        self.assertIn("误改了范围外的 other.txt", (self.wt.parent / "evidence.md").read_text("utf8"))

        # 5i. 5 个执行者后端各自的回答正文提取与空回复兼容
        # codex_script
        cs_out = "会话ID: 12345678-1234\r\n线路: direct\r\n----- Codex 汇报 -----\r\n本轮尝试：脚本后端提取成功"
        self.assertEqual(extract_attempt(unpack("codex_script", cs_out)[0]), "脚本后端提取成功")
        # codex_exec
        ce_out = "\n".join([
            json.dumps({"type": "thread.started", "thread_id": "12345678-abcd"}),
            json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "本轮尝试：exec 后端提取成功"}}),
        ])
        self.assertEqual(extract_attempt(unpack("codex_exec", ce_out)[0]), "exec 后端提取成功")
        # claude
        cl_out = json.dumps({"type": "result", "is_error": False, "result": "本轮尝试：claude 后端提取成功"})
        self.assertEqual(extract_attempt(unpack("claude", cl_out)[0]), "claude 后端提取成功")
        # antigravity
        ag_out = json.dumps({"session_id": "s1", "response": "本轮尝试：agy 后端提取成功"})
        self.assertEqual(extract_attempt(unpack("antigravity", ag_out)[0]), "agy 后端提取成功")
        # 四个真实后端在执行者写模式 exit 0 且无错误时，空正文不报错
        for name, empty_stdout in (
            ("codex_script", "会话ID: 12345678-1234\n----- Codex 汇报 -----\n(没有拿到最终消息)"),
            ("codex_exec", json.dumps({"type": "thread.started", "thread_id": "12345678-abcd"})),
            ("claude", json.dumps({"type": "result", "is_error": False, "result": ""})),
            ("antigravity", json.dumps({"session_id": "s1", "response": ""})),
        ):
            b = Backend(name, {}, self.work / "backend_calls")
            with patch.object(b, "_launch", return_value=ProcResult(0, empty_stdout, "", False, 0)), \
                    patch.object(Backend, "session_error", return_value=("", "")):
                res = b.call("prompt", cwd=self.work, role="executor", mode="write", timeout=10, expect_json=False)
                self.assertTrue(res.ok, f"{name} 空回复应允许兜底: {res.error}")
                self.assertEqual(res.text, "")

        # ProgressPrinter 尝试摘要截断到 60 字、换思路和放弃各打一行
        buf = io.StringIO()
        printer = ProgressPrinter(buf)
        printer({"stage": "improve", "event": "round_done", "current": 1, "message": "指标 10，已回退",
                 "data": {"attempt": "这是一段超过六十个字的非常长的尝试摘要用来测试终端进度输出是否会被正确截断到六十字符左右避免刷屏" * 2}})
        printer({"stage": "improve", "event": "pivot", "current": 3, "message": "连续 3 轮没有突破，已提示换思路", "data": {}})
        printer({"stage": "improve", "event": "early_stop", "current": 6, "message": "换了思路后仍连续 3 轮没有突破，已停止实验", "data": {}})
        lines = buf.getvalue().splitlines()
        self.assertEqual(len(lines), 3)
        attempt_part = lines[0].split("｜尝试：", 1)[1]
        self.assertLessEqual(len(attempt_part), 60)
        self.assertTrue(attempt_part.endswith("…"))
        self.assertIn("已提示换思路", lines[1])
        self.assertIn("已停止实验", lines[2])

    # ---------- 6. 旧配置 fork_after 别名与旧 state（fork 字段 + -forkN 分支）续跑 ----------

    def test_6_legacy_fork_after_config_and_legacy_state_resume(self):
        # 6a. 默认配置使用 pivot_after=3
        default_cfg = config(str(ROOT / "config.default.json"))
        self.assertEqual(default_cfg["improve"]["pivot_after"], 3)
        self.assertNotIn("fork_after", default_cfg["improve"])

        # 6b. 旧配置只写 fork_after 时生效；两者都写时以 pivot_after 为准
        only_fork = self.work / "only_fork.json"
        save(only_fork, improve={"fork_after": 2})
        self.assertEqual(config(str(only_fork))["improve"]["pivot_after"], 2)

        both_cfg = self.work / "both.json"
        save(both_cfg, improve={"fork_after": 2, "pivot_after": 4})
        self.assertEqual(config(str(both_cfg))["improve"]["pivot_after"], 4)

        # 直接传入仅含 fork_after 的 dict 给 settings() 也生效；非法值仍拒绝
        raw_imp = dict(default_cfg["improve"])
        raw_imp.pop("pivot_after")
        raw_imp["fork_after"] = 2
        self.assertEqual(settings({"improve": raw_imp})["pivot_after"], 2)
        for bad in (0, -1, 1.5, "3", True):
            with self.assertRaisesRegex(ValueError, "pivot_after"):
                settings({"improve": dict(default_cfg["improve"], pivot_after=bad)})
            with self.assertRaisesRegex(ValueError, "fork_after"):
                settings({"improve": dict(raw_imp, fork_after=bad)})

        # 端到端验证：仅写 fork_after=2 的旧配置文件确实在连续 2 轮无突破后触发换思路
        legacy_run_cfg = self.work / "legacy_run.json"
        cfg_copy = json.loads(json.dumps(self.cfg))
        cfg_copy["improve"].pop("pivot_after", None)
        cfg_copy["improve"]["fork_after"] = 2
        cfg_copy["improve"]["max_rounds"] = 3
        save(legacy_run_cfg, **cfg_copy)
        loaded_legacy = config(str(legacy_run_cfg))
        self.assertEqual(loaded_legacy["improve"]["pivot_after"], 2)

        self.create(
            files=["score"],
            allowed_scope=["score"],
            metric=self._metric_spec(direction="max", min_delta=5.0),
            verify_commands=[],
        )
        self.script["executor"] = ["本轮尝试：A", "本轮尝试：B", "本轮尝试：换策略C"]
        self.edits = [{"score": "11"}, {"score": "12"}, {"score": "25"}]
        captured = self._capture_prompts()
        with patch.object(Backend, "call", self.fake):
            s_alias = improve(self.folder, self.pid, cfg=loaded_legacy)
        self.assertEqual(s_alias["status"], "done", s_alias["summary"])
        self.assertIn("已提示换思路", s_alias["rounds"][2].get("pivot", ""))
        self.assertIs(captured[2].get("pivot"), True)

        # 6c. 旧 state 含 fork 字段和 -forkN 分支名时能正常续跑且不崩，证据与面板显示“换思路（旧版）”
        self.cfg["improve"].update(max_rounds=3, pivot_after=2, stop_after=2)
        self.create(
            files=["score"],
            allowed_scope=["score"],
            metric=self._metric_spec(direction="max", min_delta=5.0),
            verify_commands=[],
        )
        # 先跑 1 轮触发 partial，建立真实工作树，再改造成旧版 -fork2 状态续跑
        self.script["executor"] = ["本轮尝试：旧轮1", "本轮尝试：续跑突破"]
        self.edits = [{"score": "11"}, {"score": "25"}]
        partial = self.execute(max_calls=1)
        self.assertEqual(partial["status"], "partial")
        ev_path = self.wt.parent / "evidence.json"
        ev = read(ev_path)
        old_branch = ev["branch"]
        legacy_branch = old_branch + "-fork2"
        git(self.wt, "switch", "--no-track", "-c", legacy_branch, ev["best_commit"])
        git(self.target, "update-ref", "-d", "refs/heads/" + old_branch, ev["best_commit"])
        ev.pop("pivoted", None)
        ev.pop("pivot_pending", None)
        ev["branch"] = legacy_branch
        ev["max_rounds"] = 3
        ev["stalled"] = 0
        ev["rounds"] = [
            {"round": 0, "metric": 10.0, "kept": True, "commit": ev["baseline_head"], "reason": "基线"},
            {"round": 1, "parent": ev["baseline_head"], "branch": old_branch, "metric": 11.0,
             "experiment": True, "kept": False, "reason": "未达到改善门槛", "guard_ok": True},
            {"round": 2, "parent": ev["baseline_head"], "branch": old_branch, "metric": 11.5,
             "experiment": True, "kept": False, "reason": "未达到改善门槛", "guard_ok": True,
             "fork": legacy_branch},
        ]
        ev["tree_digest"] = digest(strict_snapshot(self.wt))
        save(ev_path, **ev)

        resumed = self.execute(max_calls=4)
        self.assertEqual(resumed["status"], "done", resumed["summary"])
        # 续跑全程保持原 -fork2 分支名不变
        self.assertEqual(resumed["branch"], legacy_branch)
        ev_md = (self.wt.parent / "evidence.md").read_text("utf8")
        self.assertIn("换思路（旧版）", ev_md)
        self.assertIn("续跑突破", ev_md)

        if shutil.which("node"):
            view = run_view(self.cfg, self.folder)
            zh_html = _render_in_node(view, tab="plans", lang="zh")["view"]
            en_html = _render_in_node(view, tab="plans", lang="en")["view"]
            self.assertIn("换思路（旧版）", zh_html)
            self.assertIn("<th>尝试</th>", zh_html)
            self.assertIn("续跑突破", zh_html)
            self.assertIn("New approach (legacy)", en_html)
            self.assertIn("<th>Attempt</th>", en_html)

        # 6d. 旧版 -fork2 状态续跑若继续无突破，识别已换过思路并在再失败 pivot_after 轮后停止，绝不再切分支
        self.cfg["improve"].update(max_rounds=8, pivot_after=2, stop_after=2)
        self.create(
            files=["score"],
            allowed_scope=["score"],
            metric=self._metric_spec(direction="max", min_delta=5.0),
            verify_commands=[],
        )
        self.script["executor"] = ["本轮尝试：旧轮", "本轮尝试：续跑失败1", "本轮尝试：续跑失败2"]
        self.edits = [{"score": "11"}, {"score": "11.2"}, {"score": "11.3"}]
        partial2 = self.execute(max_calls=1)
        self.assertEqual(partial2["status"], "partial")
        ev2_path = self.wt.parent / "evidence.json"
        ev2 = read(ev2_path)
        old_b2 = ev2["branch"]
        legacy_b2 = old_b2 + "-fork2"
        git(self.wt, "switch", "--no-track", "-c", legacy_b2, ev2["best_commit"])
        git(self.target, "update-ref", "-d", "refs/heads/" + old_b2, ev2["best_commit"])
        ev2.pop("pivoted", None)
        ev2.pop("pivot_pending", None)
        ev2["branch"] = legacy_b2
        ev2["stalled"] = 0
        ev2["rounds"] = [
            {"round": 0, "metric": 10.0, "kept": True, "commit": ev2["baseline_head"], "reason": "基线"},
            {"round": 1, "parent": ev2["baseline_head"], "branch": old_b2, "metric": 11.0,
             "experiment": True, "kept": False, "reason": "未达到改善门槛", "guard_ok": True},
            {"round": 2, "parent": ev2["baseline_head"], "branch": old_b2, "metric": 11.1,
             "experiment": True, "kept": False, "reason": "未达到改善门槛", "guard_ok": True,
             "fork": legacy_b2},
        ]
        ev2["tree_digest"] = digest(strict_snapshot(self.wt))
        save(ev2_path, **ev2)
        stopped = self.execute(max_calls=8)
        self.assertEqual(stopped["status"], "failed")
        self.assertEqual(stopped["branch"], legacy_b2)
        self.assertIn("换了思路后仍连续 2 轮没有突破，已停止实验", stopped["summary"])

    # ---------- 7. 精简后的 history 有长度上界，不再包含每轮 scope 详情 ----------

    def test_7_slim_history_bounded_and_excludes_scope(self):
        huge_rounds = [{"round": 0, "metric": 100.0, "kept": True, "commit": "a" * 40, "reason": "基线"}]
        for i in range(1, 80):
            huge_rounds.append({
                "round": i,
                "parent": "a" * 40,
                "branch": "optiscout/001-C01-20261217-000000",
                "metric": 100.0 - i * 0.1,
                "experiment": True,
                "kept": False,
                "commit": "b" * 40,
                "scope": {"ok": True, "files": {f"pkg/mod_{i}.py": "M", "extra.py": "A"}, "lines": 123},
                "attempt": f"第 {i} 轮详细尝试：" + "说明文字" * 80,
                "reason": "未达到改善门槛",
                "rejected_paths": [f"secret_{i}.txt"],
                "guard_ok": True,
            })
        hist = slim_history(huge_rounds)
        tried = failed_attempts(huge_rounds)
        self.assertLessEqual(len(hist), 12)
        self.assertLessEqual(len(tried), 12)
        self.assertEqual(hist[0]["round"], 0)
        self.assertEqual(hist[-1]["round"], 79)
        hist_json = json.dumps(hist, ensure_ascii=False)
        tried_json = json.dumps(tried, ensure_ascii=False)
        self.assertLessEqual(len(hist_json), 4500)
        self.assertLessEqual(len(tried_json), 3500)
        for item in hist:
            self.assertEqual(set(item.keys()), {"round", "attempt", "metric", "kept", "reason"})
        for forbidden in ("scope", "rejected_paths", "pkg/mod_", "guard_ok"):
            self.assertNotIn(forbidden, hist_json)

        # 端到端确认执行者提示里不含每轮 scope
        self.cfg["improve"].update(max_rounds=2, pivot_after=3, stop_after=3)
        self.create(
            files=["score"],
            allowed_scope=["score"],
            metric=self._metric_spec(direction="max", min_delta=5.0),
            verify_commands=[],
        )
        self.script["executor"] = ["本轮尝试：尝试1", "本轮尝试：尝试2"]
        self.edits = [{"score": "11"}, {"score": "25"}]
        captured = self._capture_prompts()
        s = self.execute()
        self.assertEqual(s["status"], "done", s["summary"])
        for entry in captured[1]["history"]:
            self.assertEqual(set(entry.keys()), {"round", "attempt", "metric", "kept", "reason"})
            self.assertNotIn("scope", entry)

    # ---------- 8. evidence.md、报告、面板渲染 attempt 防 XSS 与 Markdown 注入 ----------

    def test_8_attempt_xss_and_markdown_injection_safe_across_outputs(self):
        payload = (
            "<script>alert(1)</script>"
            "<img src=x onerror=alert(2)> "
            "[evil](javascript:alert(3)) **bold** | col | `code` > quote </details>"
        )
        self.cfg["improve"].update(max_rounds=2, pivot_after=1, stop_after=2)
        self.create(
            files=["score"],
            allowed_scope=["score"],
            metric=self._metric_spec(direction="max", min_delta=5.0),
            verify_commands=[],
        )
        self.script["executor"] = [
            f"本轮尝试：{payload}",
            "本轮尝试：换策略达成目标",
        ]
        self.edits = [{"score": "11"}, {"score": "25"}]
        s = self.execute()
        self.assertEqual(s["status"], "done", s["summary"])

        ev_md = (self.wt.parent / "evidence.md").read_text("utf8")
        rep_md = (self.folder / "report.md").read_text("utf8")
        for doc_md in (ev_md, rep_md):
            self.assertIn(r"\<script>", doc_md)
            self.assertIn(r"\<img", doc_md)
            self.assertIn(r"\[evil\]", doc_md)
            self.assertIn(r"\*\*bold\*\*", doc_md)
            self.assertIn(r"\| col \|", doc_md)
            self.assertIn(r"\</details>", doc_md)
            self.assertNotRegex(doc_md, r"(?<!\\)<script>")
            self.assertNotRegex(doc_md, r"(?<!\\)<img\b")
            self.assertNotIn("[evil](javascript:", doc_md)

        # 同时测试直接用 evidence_markdown 渲染含恶意 pivot/fork 字符串的记录
        synth = dict(s)
        synth["rounds"] = [
            {"round": 0, "metric": 10, "kept": True, "reason": "基线"},
            {"round": 1, "metric": 11, "kept": False, "attempt": payload,
             "reason": "未达到改善门槛", "pivot": "<script>p()</script>"},
        ]
        synth_md = evidence_markdown(synth)
        self.assertNotRegex(synth_md, r"(?<!\\)<script>")
        self.assertIn(r"\<script>p()\</script>", synth_md)

        if shutil.which("node"):
            view = run_view(self.cfg, self.folder)
            zh_plans = _render_in_node(view, tab="plans", lang="zh")["view"]
            en_plans = _render_in_node(view, tab="plans", lang="en")["view"]
            zh_report = _render_in_node(view, tab="report", lang="zh")["view"]

            for html in (zh_plans, en_plans, zh_report):
                self.assertNotIn("<script>", html)
                self.assertNotIn("<img ", html)
                self.assertNotIn('href="javascript:', html)
            self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", zh_plans)
            self.assertIn("<th>尝试</th>", zh_plans)
            self.assertIn("换思路", zh_plans)
            self.assertIn("<th>Attempt</th>", en_plans)
            self.assertIn("New approach", en_plans)


if __name__ == "__main__":
    unittest.main()
