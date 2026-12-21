"""仅使用系统临时目录中新建的仓库。模型始终由本地 fake 回放。"""
import hashlib
from pathlib import Path
from unittest.mock import patch

from optiscout.backends import Backend
from optiscout.common import digest, read, save
from optiscout.improve import adopt, discard, improve
from optiscout.pipeline import Pipeline
from optiscout.plan import _digest, approve_plan, plan, reject_plan
from optiscout.records import load_run_state, read_events
from optiscout.webui import run_view
from optiscout.winutil import fs_path
from optiscout.worktree import git, head, status
from test_batch2 import BatchCase


class ImproveCase(BatchCase):
    def setUp(self):
        super().setUp()
        self.cfg["roles"].update(executor="fake", reviewer="fake")
        self.cfg["record_root"] = str(self.work / "记录 中文")
        self.script.update(executor={"summary": "完成"}, reviewer={"verdict": "pass", "issues": []})
        self.repo("init", "-q", "-b", "main")
        self.put("project/other.txt", "old\n")
        self.put("project/score", "10\n")
        self.repo("add", ".")
        self.base_commit()
        self.base = head(self.target)
        save(self.config_file, **self.cfg)
        self.folder = Pipeline(self.options, self.cfg).execute()
        self.edits = [{"main.py": "print(1)\n"}]
        self.calls = []
        original = Backend.call

        def fake(backend, message, **kw):
            self.assertEqual(backend.name, "fake")
            role, wt = kw["role"], Path(kw["cwd"])
            self.assertEqual(wt, self.wt)
            self.assertIn("<UNTRUSTED_DATA>", message)
            self.calls.append(role)
            if role == "executor":
                edit = self.edits.pop(0)
                if callable(edit):
                    edit(wt)
                else:
                    for name, value in edit.items():
                        path = fs_path(wt) / name
                        path.parent.mkdir(parents=True, exist_ok=True)
                        if value is None:
                            path.unlink()
                        elif isinstance(value, bytes):
                            path.write_bytes(value)
                        else:
                            path.write_text(value, "utf8")
            elif hasattr(self, "review_edit"):
                self.review_edit(wt)
            return original(backend, message, **kw)
        self.fake = fake

    def repo(self, *args):
        return git(self.target, *args)

    def base_commit(self):
        self.repo("-c", "user.name=test", "-c", "user.email=test@localhost",
                  "commit", "-qm", "baseline", "--allow-empty")

    def create(self, approve=True, **fields):
        self.script["planner"].update(fields)
        doc = plan(self.folder, cfg=self.cfg)
        self.pid = doc["id"]
        self.wt = self.folder / "improve" / self.pid / "worktree"
        if approve:
            return approve_plan(self.folder, self.pid)
        return doc

    def execute(self, **opts):
        with patch.object(Backend, "call", self.fake):
            return improve(self.folder, self.pid, cfg=self.cfg, **opts)


class ImproveTests(ImproveCase):
    def test_account_pause_and_resume(self):
        self.create()
        self.edits.insert(0, {})
        self.script["executor"] = [{"_error": "Eligibility check failed"}, {"summary": "完成"}]
        self.script["reviewer"] = [{"_error": "usage_limit_exceeded"}, {"verdict": "pass", "issues": []}]
        for phase, hint in (("execute", "浏览器"), ("review", "Codex")):
            result = self.execute()
            self.assertEqual((result["status"], result["phase"]), ("partial", phase))
            self.assertIn(hint, result["summary"])
            self.assertIn("optiscout improve", result["resume_cmd"])
            self.assertNotIn("--max-calls", result["resume_cmd"])
        self.assertEqual(self.execute()["status"], "done")
        self.assertEqual(self.calls, ["executor", "executor", "reviewer", "reviewer"])

    def test_account_failure_after_write_is_not_resumable(self):
        self.create()
        self.script["executor"] = {"_error": "Eligibility check failed"}
        result = self.execute()
        self.assertEqual(result["status"], "failed")
        self.assertFalse(result["resume_cmd"])
        self.assertIn("人工核对", result["summary"])

    def test_dirty_happy_cli_adopt_discard(self):
        self.create(verify_commands=['python -c "print(123)"'])
        self.put("project/other.txt", "dirty\n")
        self.repo("add", "other.txt")
        before = status(self.target)
        config_before = (self.target / ".git/config").read_bytes()
        with patch.object(Backend, "call", self.fake):
            s = self.cli("improve", self.folder, self.pid)["data"]
        self.assertEqual(s["status"], "done", s["summary"])
        self.assertEqual(s["verification"], "通过")
        self.assertTrue(s["warnings"])
        self.assertEqual(status(self.target), before)
        self.assertEqual(self.repo("rev-parse", "refs/heads/main"), self.base)
        self.assertEqual(self.repo("symbolic-ref", "--short", "HEAD"), "main")
        self.assertEqual((self.target / "other.txt").read_text(), "dirty\n")
        self.assertEqual(s["diff_sha256"], hashlib.sha256(git(self.wt, "diff", self.base, "HEAD", raw=True)).hexdigest())
        self.assertEqual(read(self.folder / "report.json")["improvements"][0]["review"]["verdict"], "pass")
        self.assertEqual(load_run_state(self.folder)["improvements"][0]["status"], "done")
        panel = run_view(self.cfg, self.folder)
        self.assertEqual(panel["improvements"][0]["adopt_cmd"], s["adopt_cmd"])
        self.assertTrue((self.wt.parent / "evidence.md").exists())
        with self.assertRaisesRegex(ValueError, "不干净"):
            adopt(self.folder, self.pid)
        self.repo("restore", "--source=HEAD", "--staged", "--worktree", "other.txt")
        self.cli("adopt", self.folder, self.pid, "--keep-worktree")
        self.assertEqual(head(self.target), s["final_commit"])
        self.cli("discard", self.folder, self.pid)
        self.assertFalse(self.wt.exists())
        self.assertNotIn(s["branch"], self.repo("branch", "--list"))
        self.assertEqual((self.target / ".git/config").read_bytes(), config_before)

    def test_metric(self):
        self.create(files=["score"], allowed_scope=["score"],
                    metric=dict(command='python -c "import json; print(json.dumps(dict(n=int(open(\'score\').read()))))"',
                                json_path="n", direction="max", min_delta=1,
                                guards=['python -c "assert int(open(\'score\').read()) != 99"']),
                    verify_commands=['python -c "assert int(open(\'score\').read()) == 15"'])
        self.cfg["improve"].update(max_rounds=4, fork_after=2)
        self.edits = [{"score": str(n)} for n in (12, 11, 99, 15)]
        s = self.execute()
        self.assertEqual(s["status"], "done", s["summary"])
        self.assertEqual([r["kept"] for r in s["rounds"]], [True, True, False, False, True])
        self.assertEqual(s["rounds"][3]["reason"], "Guard 未通过")
        self.assertNotIn("fork", s["rounds"][3])
        self.assertEqual(s["best_value"], 15)
        self.assertEqual(s["rounds"][4]["parent"], s["rounds"][1]["commit"])
        self.assertEqual(sum(r["kept"] for r in s["rounds"][1:]), 2)
        commits = git(self.wt, "log", "--format=%s", self.base + "..HEAD").splitlines()
        self.assertEqual(len(commits), 1)
        self.assertTrue(commits[0].startswith("optiscout: "))
        self.assertIn(f"（计划 {self.pid}）", commits[0])
        self.assertEqual(self.calls, ["executor"] * 4 + ["reviewer"])
        discard(self.folder, self.pid)
        self.assertNotIn("optiscout/", self.repo("branch", "--list"))

    def test_preconditions_and_legacy_digest(self):
        doc = self.create(approve=False)
        md = self.folder / doc["md_file"]
        self.assertNotIn("metric", doc)
        legacy = {k: v for k, v in doc.items() if k not in
                  ("status", "approval", "stale_reason", "content_digest", "effective_status")}
        expected = digest([legacy, hashlib.sha256(md.read_bytes()).hexdigest()])
        self.assertEqual(_digest(doc, md), expected)
        with self.assertRaisesRegex(ValueError, "尚未批准"):
            self.execute()
        approve_plan(self.folder, self.pid)
        md.write_bytes(md.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "已修改"):
            self.execute()
        approve_plan(self.folder, self.pid)
        self.put("project/main.py", "changed")
        with self.assertRaisesRegex(ValueError, "漂移"):
            self.execute()
        self.repo("restore", "main.py")
        self.base_commit()
        with self.assertRaisesRegex(ValueError, "漂移"):
            self.execute()
        self.assertFalse(self.wt.exists())
        self.assertFalse(self.calls)

    def test_not_repository(self):
        self.create()
        state = read(self.folder / "state.json")
        standalone = self.work / "普通目录"
        standalone.mkdir()
        save(self.folder / "state.json", **dict(state, target=str(standalone)))
        with self.assertRaisesRegex(ValueError, "git init"):
            self.execute()

    def test_role_gate(self):
        self.create()
        self.cfg["review_policy"] = "cross_family"
        self.cfg["roles"].update(executor="codex_script", reviewer="codex_exec")
        with self.assertRaisesRegex(ValueError, "家族"):
            self.execute()
        self.cfg["roles"]["reviewer"] = "antigravity"
        self.cfg["role_options"]["reviewer"] = {"model": "gpt-6"}
        with self.assertRaisesRegex(ValueError, "家族"):
            self.execute()
        self.cfg["role_options"].clear()
        with self.assertRaisesRegex(ValueError, "离线"):
            self.execute()
        self.assertFalse(self.wt.exists())

    def test_scope_violations(self):
        for name, value, expected in (
                ("new.py", "new", "允许范围"), ("other.txt", "different", "允许范围"),
                ("main.py", None, "删除"), ("LICENSE.md", "text", "受保护"),
                (".github/workflows/job.yml", "on", "受保护"), ("private/secret.py", "oops", "受保护"),
                ("main.py", "a\n" * 2000, "上限"), ("main.py", b"a\0b", "二进制")):
            with self.subTest(name=name, expected=expected):
                self.cfg["improve"]["protected_paths"] = ["private/**"]
                self.create(allowed_scope=["main.py", "LICENSE.md", ".github", "private"])
                self.edits = [{name: value}]
                s = self.execute()
                self.assertEqual(s["status"], "failed")
                self.assertIn(expected, s["summary"])
                self.assertFalse(s["scope"]["ok"])
                self.assertEqual(head(self.wt), self.base)
                self.assertFalse(status(self.wt))
                self.assertEqual(head(self.target), self.base)
                self.assertFalse(s["adopt_cmd"])
                discard(self.folder, self.pid)
        self.assertNotIn("reviewer", self.calls)

    def test_rename_and_file_limit(self):
        self.create(allowed_scope=["main.py", "renamed.py"], allow_delete=["main.py"])
        self.cfg["improve"]["max_files"] = 1
        self.edits = [lambda wt: (wt / "main.py").rename(wt / "renamed.py")]
        self.assertIn("上限", self.execute()["summary"])
        self.cfg["improve"]["max_files"] = 2
        self.create()
        self.edits = [lambda wt: (wt / "main.py").rename(wt / "renamed.py")]
        s = self.execute()
        self.assertEqual(s["scope"]["files"], {"main.py": "D", "renamed.py": "A"})

    def test_outside_and_reviewer_tamper(self):
        for role, where in (("executor", "root"), ("executor", "run"), ("reviewer", "tree"),
                            ("reviewer", "root"), ("reviewer", "run")):
            with self.subTest(role=role, where=where):
                self.create()
                file = {"root": self.target, "run": self.folder, "tree": self.wt}[where] / (self.pid + ".txt")
                def touch(wt):
                    file.write_text("left intact")
                    (wt / "main.py").write_text("also left intact")
                self.edits = [touch if role == "executor" else {"main.py": "improved"}]
                if role == "reviewer":
                    self.review_edit = touch
                s = self.execute()
                self.assertEqual(s["status"], "failed")
                self.assertIn("保留现场", s["summary"])
                self.assertTrue(s["tamper_warning"])
                self.assertIsNone(s["review"])
                self.assertEqual(read_events(self.folder)[-1]["event"], "tamper_detected")
                self.assertEqual(file.read_text(), "left intact")
                self.assertEqual((self.wt / "main.py").read_text(), "also left intact")
                with self.assertRaises(ValueError):
                    adopt(self.folder, self.pid)

    def test_verify_rework_output_and_no_push(self):
        self.create(verify_commands=['python -c "print(\'pass\'+\'word=DoNotShow123\'); assert open(\'main.py\').read().strip()==\'ok\'"'])
        self.edits = [{"main.py": "bad"}, {"main.py": "ok"}]
        from optiscout import worktree
        with patch.object(worktree, "run_process", wraps=worktree.run_process) as run:
            s = self.execute()
            self.assertEqual(s["status"], "done", s["summary"])
            adopt(self.folder, self.pid)
            discard(self.folder, self.pid)
        self.assertFalse(any("push" in call.args[0] for call in run.call_args_list))
        self.assertEqual(self.calls, ["executor", "executor", "reviewer"])
        self.assertEqual([row["ok"] for row in s["checks"]], [False, True])
        for row in s["checks"]:
            self.assertNotIn("password=DoNotShow123", (self.wt.parent / row["output"]).read_text("utf8"))
            self.assertIn("疑似密钥", row["summary"])

    def test_timeout_rework_exhausted(self):
        self.cfg["improve"].update(command_timeout=.3, max_rework=1)
        self.create(verify_commands=['python -c "import time; time.sleep(10)"'])
        self.edits = [{"main.py": "bad"}, {"main.py": "still bad"}]
        s = self.execute()
        self.assertIn("返工次数", s["summary"])
        self.assertTrue(all(c["timed_out"] for c in s["checks"]))
        self.assertEqual(self.calls, ["executor", "executor"])

    def test_review_rework_conflict_and_pass(self):
        self.create()
        issue = {"message": "补充边界", "severity": "high"}
        self.script["reviewer"] = [dict(verdict=v, issues=[issue]) for v in ("rework", "pass")] + [
            {"verdict": "pass", "issues": []}]
        self.edits = [{"main.py": str(n)} for n in range(3)]
        s = self.execute()
        self.assertEqual(s["status"], "done", s["summary"])
        self.assertEqual(self.calls, ["executor", "reviewer"] * 3)
        self.assertTrue(s["reviews"][1]["conflict"])
        self.assertEqual(s["reviews"][1]["verdict"], "rework")

    def test_review_reject(self):
        self.create()
        self.script["reviewer"]["verdict"] = "reject"
        s = self.execute()
        self.assertIn("拒绝", s["summary"])
        with self.assertRaisesRegex(ValueError, "不能采纳"):
            adopt(self.folder, self.pid)

    def test_budget_metric_resume(self):
        self.cfg["improve"]["max_rounds"] = 2
        self.create(files=["score"], allowed_scope=["score"],
                    metric=dict(command='python -c "print(open(\'score\').read())"',
                                regex=r"(\d+)", direction="min"))
        self.edits = [{"score": "9"}, {"score": "7"}]
        partial = self.execute(max_calls=1)
        self.assertEqual(partial["status"], "partial", partial["summary"])
        self.assertIn("improve", partial["resume_cmd"])
        self.assertEqual(read_events(self.folder)[-1]["event"], "budget_exceeded")
        s = self.execute(max_calls=3)
        self.assertEqual(s["status"], "done", s["summary"])
        self.assertEqual([r["metric"] for r in s["rounds"]], [10, 9, 7])
        self.assertEqual(self.calls, ["executor", "executor", "reviewer"])
        self.assertEqual(s["budget"]["calls_used"], 3)
        self.assertEqual(self.execute()["final_commit"], s["final_commit"])

    def test_interrupt_after_commit_and_resume(self):
        self.create()
        with patch("optiscout.improve.Improvement.verify", side_effect=KeyboardInterrupt):
            partial = self.execute()
        self.assertEqual(partial["status"], "partial")
        s = self.execute()
        self.assertEqual(s["status"], "done", s["summary"])
        self.assertEqual(self.calls, ["executor", "reviewer"])

    def test_interrupt_between_checks_does_not_repeat(self):
        self.create(verify_commands=['python -c "print(1)"', 'python -c "print(2)"'])

        def interrupt(row):
            if row["event"] == "check_done":
                raise KeyboardInterrupt

        partial = self.execute(on_event=interrupt)
        self.assertEqual(partial["status"], "partial")
        self.assertEqual(len(partial["checks"]), 1)
        final = self.execute()
        self.assertEqual(final["status"], "done", final["summary"])
        self.assertEqual([c["summary"] for c in final["checks"]], ["1", "2"])
        self.assertEqual(self.calls, ["executor", "reviewer"])
        adopt(self.folder, self.pid)

    def test_approval_ledger_mismatch_blocks_execution(self):
        self.create()
        save(self.folder / "plan_approvals.json", approvals={})
        with self.assertRaisesRegex(ValueError, "账本"):
            self.execute()
        self.assertFalse(self.wt.exists())
        self.assertFalse(self.calls)

    def test_interrupted_write_never_replayed(self):
        def fail(wt):
            (wt / "main.py").write_text("unfinished")
            raise KeyboardInterrupt
        self.create()
        self.edits = [fail]
        s = self.execute()
        self.assertIn("未重派", s["summary"])
        self.assertIn("main.py", s["interrupted_status"])
        with self.assertRaises(ValueError):
            self.execute()
        self.assertEqual(self.calls, ["executor"])

    def test_adopt_refuses_drift_revocation_and_diff_tamper(self):
        self.create()
        s = self.execute()
        path = self.wt.parent / "evidence.json"
        saved = read(path)
        save(path, **dict(saved, diff_sha256="0" * 64))
        with self.assertRaisesRegex(ValueError, "指纹"):
            adopt(self.folder, self.pid)
        save(path, **saved)
        reject_plan(self.folder, self.pid)
        with self.assertRaises(ValueError):
            adopt(self.folder, self.pid)
        approve_plan(self.folder, self.pid)
        self.base_commit()
        with self.assertRaisesRegex(ValueError, "HEAD"):
            adopt(self.folder, self.pid)
        self.assertNotEqual(head(self.target), s["final_commit"])

    def test_command_approval_and_panel(self):
        metric = dict(command="python measure.py", regex=r"(\d+)", direction="max",
                      guards=["python guard.py", "python guard2.py"])
        self.create(approve=False, metric=metric, verify_commands=["python validate.py"])
        view = run_view(self.cfg, self.folder)["plans"][0]
        self.assertEqual(view["metric"], metric)
        self.assertEqual(view["verify_commands"], ["python validate.py"])
        with self.assertRaisesRegex(ValueError, "推送"):
            self.create(verify_commands=["git push origin main"])
        with self.assertRaisesRegex(ValueError, "regex"):
            self.create(verify_commands=[], metric=dict(metric, json_path="x"))

    def test_unicode_long_path_and_char_limit(self):
        name = "/".join(["长路径" * 8] * 8) + "/测试 文件.py"
        self.create(allowed_scope=["main.py", name])
        self.assertGreater(len(str(self.wt / name)), 260)
        s = self.execute(max_input_chars=1)
        self.assertEqual(s["status"], "partial")
        self.assertFalse(self.calls)
        self.edits = [{name: "print(42)"}]
        s = self.execute()
        self.assertEqual(s["status"], "done", s["summary"])
        self.assertEqual(s["changed_files"], [name])
        discard(self.folder, self.pid)

    def test_budget_preserves_manual_worktree_changes(self):
        self.create()
        self.assertEqual(self.execute(max_calls=0)["status"], "partial")
        (self.wt / "main.py").write_text("manual")
        with self.assertRaisesRegex(ValueError, "未重派"):
            self.execute()
        self.assertFalse(self.calls)
        self.assertEqual((self.wt / "main.py").read_text(), "manual")

    def test_time_limit_and_command_tamper(self):
        self.create(verify_commands=['python -c "open(\'../outside.txt\', \'w\').write(\'left\')"'])
        self.cfg["improve"]["max_seconds"] = .001
        self.assertEqual(self.execute()["status"], "partial")
        self.cfg["improve"]["max_seconds"] = 120
        s = self.execute()
        self.assertTrue(s["tamper_warning"])
        self.assertEqual((self.wt.parent / "outside.txt").read_text(), "left")
        self.assertEqual(self.calls, ["executor"])
