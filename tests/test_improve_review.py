"""第三批双审回归。所有真实文件和 Git 操作都限制在临时仓库。"""
import contextlib
import ctypes
import io
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from ctypes import wintypes
from pathlib import Path
from unittest.mock import patch

from optiscout import worktree
from optiscout.backends import Backend
from optiscout.cli import main
from optiscout.common import read, save, validate_improve_roles
from optiscout.improve import Improvement, adopt, discard
from optiscout.snapshot import Tamper, _unlink_readonly_win, safe_tree, strict_snapshot
from optiscout.webui import run_view
from optiscout.winutil import ProcResult, run_process
from optiscout.worktree import git, protected, validate_path
from test_improve import ImproveCase


class BoundaryTests(ImproveCase):
    def test_junction_preserves_both_targets(self):
        self.assertTrue(self.target.is_relative_to(Path(tempfile.gettempdir()).resolve()))
        self.create()
        outside = self.put("victim/nested/precious.txt", "external contents")
        main = self.put("project/untracked_user_dir/wip.txt", "user contents")

        def create_links(wt):
            for name, target in (("escape", outside.parent.parent), ("another", main.parent)):
                if os.name == "nt":
                    proc = run_process(["cmd.exe", "/d", "/c", "mklink", "/J", name, str(target)],
                                       cwd=wt, timeout=10)
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    self.assertTrue((wt / name).is_junction())
                else:
                    (wt / name).symlink_to(target, target_is_directory=True)

        self.edits = [create_links]
        with patch.object(worktree, "run_process", wraps=run_process) as run:
            s = self.execute()
        self.assertTrue(s.get("tamper_warning"), s["summary"])
        self.assertFalse(any(c.args[0][1] in ("add", "write-tree", "restore", "reset") for c in run.call_args_list))
        self.assertTrue((self.wt / "escape").exists())
        self.assertEqual(outside.read_text(), "external contents")
        self.assertEqual(main.read_text(), "user contents")
        discard(self.folder, self.pid)
        self.assertFalse(self.wt.exists())
        self.assertEqual(outside.read_text(), "external contents")
        self.assertEqual(main.read_text(), "user contents")

    def test_hardlink_hash_scope_and_discard(self):
        doc = self.create()
        victim = self.target / "other.txt"
        before = strict_snapshot(self.target)["files"]["other.txt"]

        def link(wt):
            (wt / "main.py").unlink()
            os.link(victim, wt / "main.py")

        self.edits = [link]
        s = self.execute()
        self.assertTrue(s.get("tamper_warning"), s["summary"])
        self.assertTrue(victim.samefile(self.wt / "main.py"))
        self.assertNotEqual(strict_snapshot(self.target)["files"]["other.txt"], before)
        with self.assertRaises(Tamper):
            validate_path(self.wt, doc, self.cfg["improve"], "main.py")
        discard(self.folder, self.pid)
        self.assertEqual(victim.read_text(), "old\n")
        self.assertEqual(victim.stat().st_nlink, 1)

    def test_git_rechecks_each_write(self):
        self.create()
        self.execute(max_calls=0)
        os.link(self.target / "other.txt", self.wt / "linked")
        with patch.object(worktree, "run_process", side_effect=AssertionError("不能执行 Git")):
            for cmd in (("add", "-A"), ("write-tree",), ("restore", "."), ("reset", "--hard")):
                with self.subTest(cmd=cmd), self.assertRaises(Tamper):
                    git(self.wt, *cmd)
            with self.assertRaises(Tamper):
                git(self.target, "worktree", "remove", "--force", self.wt)

    def test_discard_after_unexpected_commit(self):
        self.create()

        def unexpected(wt):
            git(wt, "-c", "user.name=test", "-c", "user.email=test@localhost",
                "commit", "-qm", "unexpected", "--allow-empty")

        self.edits = [unexpected]
        s = self.execute()
        self.assertTrue(s.get("tamper_warning"), s["summary"])
        with self.assertRaises(ValueError):
            adopt(self.folder, self.pid)
        discard(self.folder, self.pid)
        self.assertNotIn(s["branch"], self.repo("branch", "--list"))
        self.assertFalse(self.wt.exists())

    def test_discard_manually_missing_tree(self):
        self.create()
        s = self.execute(max_calls=0)
        shutil.rmtree(self.wt)
        discard(self.folder, self.pid)
        self.assertNotIn(s["branch"], self.repo("branch", "--list"))
        self.assertNotIn("prunable", self.repo("worktree", "list", "--porcelain"))

    def test_discard_still_requires_ownership(self):
        self.create()
        self.execute(max_calls=0)
        file = self.wt.parent / "evidence.json"
        original = read(file)
        for invalid in ({"branch": "main"}, {"git_dir": str(self.target / ".git")},
                        {"worktree": str(self.target)}):
            save(file, **dict(original, **invalid))
            with self.assertRaises(ValueError):
                discard(self.folder, self.pid)
            self.assertTrue(self.wt.exists())
            self.assertEqual(self.repo("rev-parse", "main"), self.base)
        save(file, **original)
        discard(self.folder, self.pid)

    def test_case_sensitive_scope(self):
        self.create(allowed_scope=["main.py", "src/foo.py"])
        self.edits = [{"SRC/FOO.PY": "bad"}]
        self.assertIn("允许范围", self.execute()["summary"])
        self.assertFalse((self.wt / "SRC/FOO.PY").exists())

    def test_case_only_rename_rollback_preserves_tracked_file(self):
        self.create()

        def rename(wt):
            # Git 检出工作树时可能转换换行符，比较同一工作树改名前后的原始字节。
            self.original_main = (wt / "main.py").read_bytes()
            (wt / "main.py").rename(wt / "MAIN.PY")
            self.assertIn("MAIN.PY", os.listdir(wt))

        self.edits = [rename]
        s = self.execute()
        self.assertEqual(s["status"], "failed")
        self.assertIn("允许范围", s["summary"])
        self.assertEqual(git(self.wt, "status", "--porcelain"), "")
        self.assertEqual((self.wt / "main.py").read_bytes(), self.original_main)

    def test_empty_directories(self):
        for name in ("outside_empty", ".github/workflows"):
            self.create()
            def add(wt):
                (wt / name).mkdir(parents=True)
                (wt / "main.py").write_text("ok")
            self.edits = [add]
            s = self.execute()
            self.assertEqual(s["status"], "failed", s["summary"])
            self.assertFalse((self.wt / name).exists())
            self.assertFalse(self.repo("status", "--porcelain"))

    def test_normalized_admin_dir(self):
        self.create()
        s = self.execute(max_calls=0)
        admin = Path(s["git_dir"])
        s["git_dir"] = str(admin / ".." / admin.name)
        worktree.check_location(self.target, self.wt, s)

    def test_prepare_failure_records_stop(self):
        self.create()
        with patch("optiscout.improve.status", side_effect=["", "?? unexpected"]):
            with self.assertRaisesRegex(ValueError, "不干净"):
                self.execute()
        self.assertEqual(read(self.wt.parent / "evidence.json")["status"], "failed")
        self.assertFalse(self.calls)
        discard(self.folder, self.pid)

    def test_ignored_link_also_stops(self):
        self.create()
        outside = self.put("outside.txt", "save")
        def hidden(wt):
            (wt / ".gitignore").write_text("ignored/\n")
            (wt / "ignored").mkdir()
            os.link(outside, wt / "ignored" / "data")
        self.edits = [hidden]
        s = self.execute()
        self.assertTrue(s["tamper_warning"])
        self.assertIn("ignored/data", s["summary"])
        discard(self.folder, self.pid)
        self.assertEqual(outside.read_text(), "save")


class RuleTests(unittest.TestCase):
    def test_protected_paths(self):
        for name in ("src/hooks/useAuth.js", "app/hooks/index.ts", "src/license_check.py",
                     "tools/copying_utils.py", "src/LICENSE.tools/parse.py"):
            self.assertFalse(protected(name, {"protected_paths": []}), name)
        for name in ("hooks/a", ".git/hooks/pre-commit", ".husky/x", ".githooks/y", "LICENSe",
                     "pkg/LICENSE.md", "LICENSE-APACHE", "COPYING", "pkg/COPYING.txt", ".github/workflows/"):
            self.assertTrue(protected(name, {"protected_paths": []}), name)


class ExperimentTests(ImproveCase):
    def measured(self, verify=None, delta=1, direction="max"):
        self.cfg["improve"].update(max_rounds=1)
        self.create(files=["score", "main.py"], allowed_scope=["score", "main.py"],
                    metric=dict(command='python -c "print(open(\'score\', encoding=\'utf8\').read())"', regex=r"([0-9.]+)",
                                direction=direction, min_delta=delta,
                                guards=['python -c "assert open(\'main.py\', encoding=\'utf8\').read() != \'broken\'"']),
                    verify_commands=verify or [])

    def test_verify_rework_at_best(self):
        self.measured(['python -c "assert open(\'main.py\', encoding=\'utf8\').read()==\'fixed\'"'])
        self.edits = [{"score": "20"}, {"main.py": "fixed"}]
        s = self.execute()
        self.assertEqual(s["status"], "done", s["summary"])
        self.assertEqual(s["best_value"], 20)
        self.assertEqual([r["kept"] for r in s["rounds"]], [True, True, True])
        commits = git(self.wt, "log", "--format=%s", self.base + "..HEAD").splitlines()
        self.assertEqual(len(commits), 1)
        self.assertTrue(commits[0].startswith("optiscout: "))
        self.assertEqual(git(self.wt, "rev-parse", "HEAD^{tree}"),
                         git(self.wt, "rev-parse", s["rounds"][2]["commit"] + "^{tree}"))

    def test_review_rework_rejects_regression(self):
        self.measured()
        self.script["reviewer"] = [dict(verdict=v, issues=[]) for v in ("rework", "pass")]
        self.edits = [{"score": "15"}, {"main.py": "fixed", "score": "14"}, {"main.py": "fixed"}]
        s = self.execute()
        self.assertEqual(s["status"], "done", s["summary"])
        self.assertEqual([r["kept"] for r in s["rounds"]], [True, True, False, True])
        self.assertEqual(s["best_value"], 15)

    def test_decimal_threshold(self):
        self.put("project/score", "0.2")
        self.repo("add", "score")
        self.base_commit()
        self.measured(delta=.1)
        self.edits = [{"score": "0.3"}]
        s = self.execute()
        self.assertEqual(s["status"], "done", s["summary"])
        self.assertEqual(s["best_value"], .3)

    def test_rework_large_score_must_still_clear_baseline_threshold(self):
        base = 10**12
        self.put("project/score", str(base))
        self.repo("add", "score")
        self.base_commit()
        self.measured()
        self.script["reviewer"] = [dict(verdict=v, issues=[]) for v in ("rework", "pass")]
        self.edits = [{"score": str(base + 1)}, {"score": str(base), "main.py": "fixed"},
                      {"score": str(base + .5), "main.py": "fixed"}]
        s = self.execute()
        self.assertEqual(s["status"], "failed", s["summary"])
        self.assertEqual([r["kept"] for r in s["rounds"]], [True, True, False, False])
        self.assertEqual(s["best_value"], base + 1)
        self.assertEqual(s["final_commit"], s["best_commit"])
        self.assertEqual(git(self.wt, "rev-parse", s["final_commit"] + "^{tree}"),
                         git(self.wt, "rev-parse", s["rounds"][1]["commit"] + "^{tree}"))
        self.assertFalse(s["adopt_cmd"])

    def test_rework_tolerance_does_not_accumulate(self):
        self.measured(direction="min")
        self.script["reviewer"] = [dict(verdict=v, issues=[]) for v in ("rework", "rework", "pass")]
        self.edits = [{"score": "2"}, {"score": "2.0000000000015"}, {"score": "2.000000000003"}]
        s = self.execute()
        self.assertEqual(s["status"], "failed", s["summary"])
        self.assertEqual([r["kept"] for r in s["rounds"]], [True, True, True, False])
        self.assertEqual(s["best_value"], 2)
        self.assertEqual(s["final_commit"], s["best_commit"])
        self.assertEqual(git(self.wt, "rev-parse", s["final_commit"] + "^{tree}"),
                         git(self.wt, "rev-parse", s["rounds"][2]["commit"] + "^{tree}"))
        self.assertFalse(s["adopt_cmd"])

    def test_rework_delete_own_helper(self):
        self.create(allowed_scope=["src", "main.py"])
        self.script["reviewer"] = [dict(verdict=v, issues=[]) for v in ("rework", "pass")]
        self.edits = [{"src/helper.py": "temporary"}, {"src/helper.py": None, "main.py": "inlined"}]
        s = self.execute()
        self.assertEqual(s["status"], "done", s["summary"])
        self.assertEqual(s["changed_files"], ["main.py"])

    def test_command_cache_and_dirty_details(self):
        self.create(verify_commands=[
            'python -c "import os,pathlib; e=os.environ; assert \'-p no:cacheprovider\' in e[\'PYTEST_ADDOPTS\']; '
            'p=pathlib.Path(e[\'COVERAGE_FILE\']); assert p.parent==pathlib.Path(e[\'RUFF_CACHE_DIR\']).parent'
            '==pathlib.Path(e[\'MYPY_CACHE_DIR\']).parent; p.write_text(\'ok\'); print(p)"',
            'python -c "open(\'unwanted.cache\', \'w\').write(\'x\')"'])
        s = self.execute()
        self.assertTrue(s["checks"][0]["ok"], s["checks"])
        self.assertFalse(Path(s["checks"][0]["summary"]).exists())
        self.assertIn("unwanted.cache", s["summary"])
        self.assertIn("unwanted.cache", str(s["tamper_warning"]))

    def test_review_timeout_and_bad_json_resume(self):
        self.create()
        self.script["reviewer"] = [{"_error": "调用超时"}, "not JSON", {"verdict": "pass", "issues": []}]
        for _ in range(2):
            s = self.execute()
            self.assertEqual(s["status"], "partial", s["summary"])
            self.assertTrue(s["resume_cmd"])
            self.assertEqual(s["phase"], "review")
        self.assertEqual(self.execute()["status"], "done")
        self.assertEqual(self.calls, ["executor", "reviewer", "reviewer", "reviewer"])

    def test_last_second_pass(self):
        self.create()
        original = Improvement.remaining

        def remaining(engine, limit):
            if engine.s["reviews"]:
                raise AssertionError("审查通过后又检查了时限")
            return original(engine, limit)
        with patch.object(Improvement, "remaining", remaining):
            s = self.execute()
        self.assertEqual(s["status"], "done", s["summary"])
        self.assertEqual(self.calls.count("reviewer"), 1)


class BackendTests(ImproveCase):
    def capture(self, name, mode="write"):
        fake = self.put("fake-exe", "stub")
        b = Backend(name, {"exe": str(fake), "task_script": "mock.ps1", "sandbox": "write"})
        with patch("optiscout.backends.serial", return_value=contextlib.nullcontext()), \
                patch("optiscout.backends.google_signed", return_value=True), \
                patch("optiscout.backends.run_process", return_value=ProcResult(0, "", "", False, 0)) as launch:
            b._launch("prompt", self.work / "task.md", self.work,
                      "executor" if mode == "write" else "reviewer", mode, 60)
        return launch.call_args.args[0], launch.call_args.kwargs

    def test_claude_write_tools(self):
        cmd, kwargs = self.capture("claude")
        self.assertIn("Edit", cmd[cmd.index("--tools") + 1])
        self.assertIn("Write", cmd[cmd.index("--tools") + 1])
        self.assertIn("编辑", kwargs["input_text"])
        readonly, _ = self.capture("claude", "read")
        self.assertEqual(readonly[readonly.index("--tools") + 1], "")

    @unittest.skipUnless(os.name == "nt", "agy 仅在 Windows 验签")
    def test_agy_write_prompt(self):
        cmd, _ = self.capture("antigravity")
        self.assertIn("编辑", cmd[cmd.index("-p") + 1])
        self.assertNotIn("--dangerously-skip-permissions", cmd)
        readonly, _ = self.capture("antigravity", "read")
        self.assertIn("不修改文件", readonly[readonly.index("-p") + 1])

    def test_readonly_executor_rejected_before_creation(self):
        self.create()
        for name in ("magpie", "codex_exec", "codex_script"):
            self.cfg["roles"].update(executor=name, reviewer="antigravity")
            self.cfg["backends"].setdefault(name, {})["sandbox"] = "read-only"
            with self.assertRaisesRegex(ValueError, "写入"):
                self.execute()
            self.assertFalse(self.wt.exists())
        self.assertFalse(self.calls)

    def test_script_timeout_and_logs(self):
        cmd, kwargs = self.capture("codex_script")
        self.assertEqual(int(cmd[cmd.index("-TimeoutSec") + 1]), kwargs["timeout"] - 15)
        self.create()
        original = Backend._attempt

        def logs(backend, *args, **kw):
            file = backend.calls / "codex" / "session" / "log.txt"
            file.parent.mkdir(parents=True)
            file.write_text("log\npassword=DoNotShow123", "utf8")
            return original(backend, *args, **kw)
        with patch.object(Backend, "_attempt", logs):
            s = self.execute()
        self.assertEqual(s["status"], "done", s["summary"])
        files = list((self.wt.parent / "calls").glob("codex-*/session/log.txt"))
        self.assertEqual(len(files), 2)
        self.assertTrue(all("DoNotShow123" not in f.read_text("utf8") for f in files))

    def test_model_family_aliases(self):
        self.cfg["review_policy"] = "cross_family"
        self.cfg["roles"].update(executor="codex_exec", reviewer="antigravity")
        for a, b in (("o1", "o3-mini"), ("o4-mini", "gpt-6"), ("sonnet", "opus"), ("haiku", "claude-4"),
                     ("Qwen-3", "qwq"), ("llama3", "llama4"), ("mixtral", "mistral"), ("glm-5", "chatglm")):
            self.cfg["role_options"].update(executor={"model": a}, reviewer={"model": b})
            with self.subTest(a=a, b=b), self.assertRaisesRegex(ValueError, "家族"):
                validate_improve_roles(self.cfg)


class DeliveryTests(ImproveCase):
    def terminal(self, *args, code=0):
        save(self.config_file, **self.cfg)
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err, \
                patch.object(Backend, "call", self.fake):
            rc = main([str(v) for v in args] + ["--config", str(self.config_file)])
        self.assertEqual(rc, code, out.getvalue() + err.getvalue())
        return out.getvalue() + err.getvalue()

    def test_progress_and_chinese_summary(self):
        self.put("project/other.txt", "dirty")
        self.cfg["improve"]["max_rounds"] = 2
        self.create(files=["score"], allowed_scope=["score"],
                    metric=dict(command='python -c "print(open(\'score\', encoding=\'utf8\').read())"', regex=r"(\d+)",
                                direction="max", guards=['python -c "print(1)"']))
        self.edits = [{"score": "15"}, {"score": "14"}]
        self.script["reviewer"] = {"verdict": "pass", "issues": [{"severity": "low", "message": "说明"}]}
        out = self.terminal("improve", self.pid, "--run-dir", self.folder)
        for value in ("第 1 轮", "第 2 轮", "执行者", "审查员", "Guard 通过", "指标 15", "已回退",
                      "审查 通过", "低 说明", "告警：", "人工验收：", "确认采纳合并：", "放弃并清理：", "evidence.md"):
            self.assertIn(value, out)
        self.assertNotIn("pass", out)

    def test_report_review_and_copyable_commands(self):
        self.create()
        self.script["reviewer"] = {"verdict": "pass", "issues": [{"severity": "low", "message": "建议"}]}
        s = self.execute()
        report = (self.folder / "report.md").read_text("utf8").split("## 改进与交叉审查")[-1]
        for key in ("worktree", "adopt_cmd", "discard_cmd", "evidence_path"):
            self.assertIn(chr(96) + s[key] + chr(96), report)
        self.assertIn("审查　通过", report)
        self.assertIn("低　建议", report)
        self.assertNotIn("'verdict'", report)

    def test_bad_metric_approval(self):
        self.create(approve=False)
        path = self.folder / "plans" / (self.pid + ".json")
        for bad in ("broken", {"direction": "max", "guards": "wrong"}):
            save(path, **dict(read(path), metric=bad))
            out = self.terminal("approve", self.folder, self.pid, code=1)
            self.assertIn("metric.", out)
            self.assertNotIn("indices must be", out)
        self.assertFalse((self.folder / "plan_approvals.json").exists())

    def test_all_argument_forms(self):
        for mode in ("positional", "flag", "unique"):
            with self.subTest(mode=mode):
                # 三轮复用同一候选，采纳时只改非证据文件。
                self.create(approve=False, files=["other.txt"], allowed_scope=["other.txt"])
                args = {"positional": [self.folder, self.pid], "flag": [self.pid, "--run-dir", self.folder],
                        "unique": [self.pid, "--config", self.config_file]}[mode]
                self.cli("reject", *args, "先等等")
                self.assertEqual(read(self.folder / "plan_approvals.json")["approvals"][self.pid]["reason"], "先等等")
                self.cli("approve", *args)
                self.edits = [{"other.txt": mode}]
                with patch.object(Backend, "call", self.fake):
                    s = self.cli("improve", *args)["data"]
                self.assertEqual(s["status"], "done")
                self.assertIn("不影响已合并的代码", self.cli("adopt", *args, "--keep-worktree")["data"]["summary"])
                self.assertEqual((self.target / "other.txt").read_text(encoding="utf8"), mode)
                self.cli("discard", *args)
                self.assertFalse(self.wt.exists())

    def test_ambiguous_id_refused(self):
        self.create()
        shutil.copytree(self.folder, self.folder.parent / "duplicate")
        for action in ("approve", "reject", "improve", "adopt", "discard"):
            result = self.cli(action, self.pid, "--config", self.config_file, code=1)
            self.assertIn("不唯一", result["error"]["message"])
        self.assertFalse(self.calls)

    def test_unreadable_plans_prevents_implicit_selection(self):
        self.create(approve=False)
        sibling = self.folder.parent / "inaccessible"
        shutil.copytree(self.folder, sibling)
        scandir = os.scandir

        def deny_one(path):
            if Path(path) == sibling / "plans":
                raise PermissionError("拒绝访问")
            return scandir(path)

        with patch("optiscout.records.os.scandir", side_effect=deny_one):
            for action in ("approve", "reject", "improve", "adopt", "discard"):
                with self.subTest(action=action):
                    out = self.terminal(action, self.pid, code=1)
                    self.assertIn("无法完整扫描", out)
                    self.assertIn("--run-dir", out)
            self.assertFalse((self.folder / "plan_approvals.json").exists())
            self.assertFalse((sibling / "plan_approvals.json").exists())
            self.terminal("approve", self.pid, "--run-dir", self.folder)
        self.assertFalse(self.calls)

    def test_repeated_run_dir_refused_for_all_plan_actions(self):
        self.create(approve=False)
        sibling = self.folder.parent / "duplicate"
        shutil.copytree(self.folder, sibling)
        for action in ("approve", "reject", "improve", "adopt", "discard"):
            for args in ((action, self.pid, "--run-dir", self.folder, "--run-dir", sibling),
                         ("--run-dir", self.folder, action, self.pid, f"--run-dir={sibling}")):
                with self.subTest(args=args):
                    self.assertIn("运行目录重复指定", self.terminal(*args, code=1))
        for folder in (self.folder, sibling):
            self.assertFalse((folder / "plan_approvals.json").exists())
        self.assertFalse(self.calls)

    def test_reject_explicit_run_dir_with_local_plan_named_directory(self):
        self.create(approve=False)
        (self.work / self.pid).mkdir()
        with contextlib.chdir(self.work):
            self.terminal("reject", self.pid, "--run-dir", self.folder, "需要调整")
        decision = read(self.folder / "plan_approvals.json")["approvals"][self.pid]
        self.assertEqual((decision["decision"], decision["reason"]), ("rejected", "需要调整"))

    def test_explicit_plan_id_and_markdown_require_exact_case(self):
        self.create(approve=False)
        for action in ("approve", "reject", "improve"):
            with self.subTest(action=action):
                out = self.terminal(action, self.pid.lower(), "--run-dir", self.folder, code=1)
                self.assertIn("计划不存在", out)
                self.assertNotIn("内容已修改", out)
        md = self.folder / "plans" / (self.pid + ".md")
        md.rename(md.with_name(md.name.lower()))
        self.assertIn("计划不存在", self.terminal("approve", self.folder, self.pid, code=1))
        self.assertFalse((self.folder / "plan_approvals.json").exists())

    def test_adopt_dirty_and_drift_guidance(self):
        self.create()
        self.execute()
        self.put("project/dirty.txt", "work in progress")
        (self.wt / "temporary.txt").write_text("temp")
        with self.assertRaisesRegex(ValueError, "dirty.txt.*temporary.txt"):
            adopt(self.folder, self.pid)
        self.base_commit()
        with self.assertRaises(ValueError) as failure:
            adopt(self.folder, self.pid)
        message = str(failure.exception)
        for token in ("HEAD", "optiscout plan", "--only C02", "Read-Host", "optiscout approve", "optiscout improve"):
            self.assertIn(token, message)

    def test_detached_and_repeat_adopt(self):
        self.create()
        self.execute()
        self.repo("switch", "--detach", self.base)
        with self.assertRaisesRegex(ValueError, "分离 HEAD"):
            adopt(self.folder, self.pid)
        self.repo("switch", "main")
        adopt(self.folder, self.pid)
        with self.assertRaisesRegex(ValueError, "已采纳"):
            adopt(self.folder, self.pid)

    def test_budget_cli_and_panel_after_copy(self):
        self.create()
        view = run_view(self.cfg, self.folder)
        plan = view["plans"][0]
        self.assertEqual(plan["allowed_scope"], ["main.py"])
        self.assertIn("optiscout improve", plan["improve_cmd"])
        out = self.terminal("improve", self.folder, self.pid, "--max-calls", "0", code=1)
        self.assertEqual(read(self.wt.parent / "evidence.json")["budget_reason"], "calls")
        self.assertIn("续跑：", out)
        self.assertIn("--max-calls 16", out)
        self.assertEqual(out.count("模型预算已用完"), 1)
        copied = self.folder.parent / "copy_with_space 中文"
        shutil.copytree(self.folder, copied)
        path = copied / "improve" / self.pid / "evidence.json"
        for status, cmd in (("partial", "resume_cmd"), ("done", "adopt_cmd"), ("failed", "discard_cmd")):
            save(path, **dict(read(path), status=status, resume_cmd="untrusted", adopt_cmd="untrusted",
                              discard_cmd="untrusted"))
            view = run_view(self.cfg, copied)
            self.assertFalse(view["plans"][0]["improve_cmd"])
            for data in (view, view["report"]):
                row = data["improvements"][0]
                self.assertIn(str(copied), row[cmd])
                self.assertNotIn("untrusted", [row[k] for k in ("resume_cmd", "adopt_cmd", "discard_cmd")])
                if status == "partial":
                    self.assertIn("--max-calls 16", row[cmd])

    def test_resume_raises_exhausted_character_budget(self):
        self.create()
        s = self.execute(max_input_chars=1)
        self.assertEqual(s["budget_reason"], "input_chars")
        self.assertIn("--max-calls", s["resume_cmd"])
        self.assertIn("--max-input-chars", s["resume_cmd"])
        self.assertGreaterEqual(int(s["resume_cmd"].split()[-1]), s["required_input_chars"])

    def test_zero_improvement_verify_failure_cannot_rework_to_done(self):
        self.cfg["improve"].update(max_rounds=1)
        self.create(files=["score", "main.py"], allowed_scope=["score", "main.py"],
                    metric=dict(command='python -c "print(open(\'score\', encoding=\'utf8\').read())"', regex=r"([0-9.]+)",
                                direction="max", min_delta=5, guards=[]),
                    verify_commands=['python -c "assert open(\'main.py\', encoding=\'utf8\').read()==\'fixed\'"'])
        self.edits = [{"score": "11"}, {"main.py": "fixed"}]
        s = self.execute()
        self.assertEqual(s["status"], "failed", s["summary"])
        self.assertIn("没有可保留的改进", s["summary"])
        self.assertFalse(s["adopt_cmd"])
        self.assertEqual(s["reworks"], 0)

    def test_rework_float_precision_tolerance(self):
        self.put("project/score", "0.2")
        self.repo("add", "score")
        self.base_commit()
        self.cfg["improve"].update(max_rounds=1)
        self.create(files=["score", "main.py"], allowed_scope=["score", "main.py"],
                    metric=dict(command='python -c "print(open(\'score\', encoding=\'utf8\').read())"', regex=r"([0-9.]+)",
                                direction="max", min_delta=0.1, guards=[]),
                    verify_commands=['python -c "assert open(\'main.py\', encoding=\'utf8\').read()==\'fixed\'"'])
        self.edits = [{"score": "0.3"}, {"main.py": "fixed", "score": "0.29999999999999993"}]
        s = self.execute()
        self.assertEqual(s["status"], "done", s["summary"])
        self.assertEqual([r["kept"] for r in s["rounds"]], [True, True, True])

    def kernel32(self):
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        k32.CreateFileW.restype = wintypes.HANDLE
        k32.GetFileInformationByHandleEx.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
        k32.GetFileInformationByHandleEx.restype = wintypes.BOOL
        k32.SetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
        k32.SetFileInformationByHandle.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL
        return k32

    def readonly_junction(self, junc, target):
        class BasicInfo(ctypes.Structure):
            _fields_ = [("a", ctypes.c_longlong), ("b", ctypes.c_longlong), ("c", ctypes.c_longlong),
                        ("d", ctypes.c_longlong), ("attr", wintypes.DWORD)]

        attrs = target.stat().st_file_attributes
        subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(junc), str(target)],
                       check=True, capture_output=True)
        self.assertTrue(junc.is_junction())
        k32 = self.kernel32()
        h = k32.CreateFileW(str(junc), 0x0180, 0x7, None, 3, 0x02200000, None)
        self.assertNotEqual(h, wintypes.HANDLE(-1).value)
        try:
            bi = BasicInfo()
            self.assertTrue(k32.GetFileInformationByHandleEx(h, 0, ctypes.byref(bi), ctypes.sizeof(bi)))
            self.assertTrue(bi.attr & stat.FILE_ATTRIBUTE_REPARSE_POINT)
            updated = BasicInfo(0, 0, 0, 0, bi.attr | stat.FILE_ATTRIBUTE_READONLY)
            self.assertTrue(k32.SetFileInformationByHandle(h, 0, ctypes.byref(updated), ctypes.sizeof(updated)))
        finally:
            self.assertTrue(k32.CloseHandle(h))
        self.assertTrue(junc.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_READONLY)
        self.assertEqual(target.stat().st_file_attributes, attrs)

    @unittest.skipUnless(os.name == "nt", "Windows 只读联接和硬链接测试")
    def test_readonly_junction_and_hardlink_discard_preserves_target(self):
        self.create()
        outside_file = self.put("ro_outside/keep.txt", "readonly target")
        outside_dir = outside_file.parent
        attrs = outside_dir.stat().st_file_attributes
        os.chmod(outside_file, stat.S_IREAD)

        def inject(wt):
            self.readonly_junction(wt / "ro_junc", outside_dir)
            os.link(outside_file, wt / "ro_hard.txt")

        self.edits = [inject]
        try:
            s = self.execute()
            self.assertEqual(s["status"], "failed", s["summary"])
            self.assertTrue(s.get("tamper_warning"), s["summary"])
            discard(self.folder, self.pid)
            self.assertFalse(self.wt.exists())
            self.assertEqual(outside_file.read_text(encoding="utf8"), "readonly target")
            self.assertEqual(outside_file.stat().st_nlink, 1)
            self.assertTrue(outside_file.stat().st_file_attributes & stat.FILE_ATTRIBUTE_READONLY)
            self.assertEqual(outside_dir.stat().st_file_attributes, attrs)
        finally:
            os.chmod(outside_file, stat.S_IWRITE)

    @unittest.skipUnless(os.name == "nt", "Windows 共享删除语义")
    def test_busy_junction_restores_readonly_on_failure(self):
        outside = self.put("outside/file", "keep")
        attrs = outside.parent.stat().st_file_attributes
        tree = self.work / "tree"
        tree.mkdir()
        junc = tree / "busy"
        self.readonly_junction(junc, outside.parent)
        before = junc.lstat().st_file_attributes
        k32 = self.kernel32()
        # 打开联接本身，不共享删除，真实触发 ERROR_SHARING_VIOLATION。
        h = k32.CreateFileW(str(junc), 0x80000000, 3, None, 3, 0x02200000, None)
        self.assertNotEqual(h, wintypes.HANDLE(-1).value)
        try:
            with self.assertRaises(Tamper) as caught:
                safe_tree(tree, unlink=True)
            self.assertEqual(caught.exception.__cause__.winerror, 32)
            self.assertEqual(junc.lstat().st_file_attributes, before)
            self.assertEqual(outside.parent.stat().st_file_attributes, attrs)
        finally:
            self.assertTrue(k32.CloseHandle(h))
            safe_tree(tree, unlink=True)
        self.assertFalse(junc.exists())
        self.assertEqual(outside.read_bytes(), b"keep")

    @unittest.skipUnless(os.name == "nt", "Windows 只读属性恢复故障")
    def test_hardlink_restore_failure_reports_path_and_keeps_original_error(self):
        outside = self.put("outside.txt", "keep")
        tree = self.work / "tree"
        tree.mkdir()
        link = tree / "ro_hard.txt"
        for busy in (False, True):
            with self.subTest(busy=busy):
                os.link(outside, link)
                os.chmod(outside, stat.S_IREAD)
                k32 = self.kernel32()
                setter = k32.SetFileInformationByHandle
                h = None

                def fail_restore(handle, kind, ptr, size):
                    if ptr._obj.FileAttributes & stat.FILE_ATTRIBUTE_READONLY:
                        ctypes.set_last_error(5)
                        return 0
                    return setter(handle, kind, ptr, size)

                try:
                    if busy:
                        h = k32.CreateFileW(str(link), 0x80000000, 3, None, 3, 0x02200000, None)
                        self.assertNotEqual(h, wintypes.HANDLE(-1).value)
                    with patch.object(k32, "SetFileInformationByHandle", side_effect=fail_restore) as calls, \
                            patch("optiscout.snapshot.ctypes.WinDLL", return_value=k32), \
                            self.assertRaises(Tamper) as caught:
                        safe_tree(tree, unlink=True)
                    self.assertEqual(calls.call_count, 2)
                    self.assertEqual(caught.exception.__cause__.winerror, 32 if busy else 5)
                    self.assertIn("无法恢复链接只读属性", str(caught.exception))
                    self.assertIn("ro_hard.txt", str(caught.exception))
                    self.assertEqual(link.exists(), busy)
                    self.assertEqual(outside.read_bytes(), b"keep")
                finally:
                    if h is not None:
                        self.assertTrue(k32.CloseHandle(h))
                    os.chmod(outside, stat.S_IWRITE)
                    link.unlink(missing_ok=True)

    @unittest.skipUnless(os.name == "nt", "Windows 错误码")
    def test_windows_open_error_has_winerror_and_filename(self):
        path = self.work / "missing_link"
        with self.assertRaises(OSError) as caught:
            _unlink_readonly_win(path, False)
        self.assertEqual(caught.exception.winerror, 2)
        self.assertEqual(caught.exception.filename, str(path))
        self.assertIn("无法打开只读链接句柄", str(caught.exception))

    def test_plan_arg_resolution_corrupt_sibling_case_and_reject_errors(self):
        self.create()
        # L2: reject 重复目录与缺失路径提示准确
        out_dup = self.terminal("reject", "sample", self.pid, "--run-dir", self.folder, code=1)
        self.assertIn("运行目录重复指定", out_dup)
        missing_dir = self.work / "no_such_run_dir"
        out_miss = self.terminal("reject", missing_dir, self.pid, code=1)
        self.assertIn("运行目录不存在", out_miss)
        # G4: 小写编号不报误导性“内容已修改”
        out_case = self.terminal("improve", self.pid.lower(), code=1)
        self.assertIn("计划不存在或编号不唯一", out_case)
        self.assertNotIn("内容已修改", out_case)
        # G4: 同名计划的兄弟目录 state.json 损坏时仍识别冲突，不静默选错
        sibling = Path(self.cfg["record_root"]) / "corrupt_sibling"
        shutil.copytree(self.folder, sibling)
        (sibling / "state.json").write_text("{broken", encoding="utf8")
        out_amb = self.terminal("approve", self.pid, code=1)
        self.assertIn("编号不唯一", out_amb)

    def test_ignored_cleanup_and_pruned_worktree_discard(self):
        # L4: 忽略文件违规回退后不残留在工作树
        self.put("project/.gitignore", "ignored.tmp\n")
        self.repo("add", ".gitignore")
        self.base_commit()
        self.create(allowed_scope=["main.py", "ignored.tmp"])
        self.edits = [{"ignored.tmp": "secret"}]
        s = self.execute()
        self.assertEqual(s["status"], "failed")
        self.assertFalse((self.wt / "ignored.tmp").exists())
        # L1: 手工删目录并 git worktree prune 后 discard 给明确中文 ValueError
        shutil.rmtree(self.wt)
        self.repo("worktree", "prune")
        with self.assertRaisesRegex(ValueError, "管理记录已被清理或不存在"):
            discard(self.folder, self.pid)

    def test_non_git_approved_plan_has_no_improve_command(self):
        project = self.work / "no_git"
        shutil.copytree(self.target, project, ignore=shutil.ignore_patterns(".git"))
        run = self.folder.parent / "non_git"
        self.cli("run", project, "--run-dir", run, "--offline", "--config", self.config_file)
        pid = self.cli("plan", run, "--offline", "--config", self.config_file)["data"]["id"]
        out = self.terminal("approve", run, pid)
        self.assertIn("已批准计划", out)
        self.assertNotIn("optiscout improve", out)
        plan = run_view(self.cfg, run)["plans"][0]
        self.assertEqual(plan["effective_status"], "approved")
        self.assertIsNone(plan["baseline_head"])
        self.assertEqual(plan["improve_cmd"], "")

    def test_time_budget_never_increases_model_budget(self):
        self.create()
        for seconds in (.001, 1.0):
            with self.subTest(seconds=seconds):
                self.cfg["improve"]["max_seconds"] = seconds
                s = self.execute()
                self.assertEqual(s["status"], "partial", s["summary"])
                self.assertEqual(s["budget_reason"], "seconds")
                self.assertEqual(s["budget"]["calls_used"], 0)
                self.assertIn("optiscout improve", s["resume_cmd"])
                self.assertNotIn("--max-", s["resume_cmd"])
        self.cfg["improve"]["max_seconds"] = 120
        resumed = self.execute()
        self.assertEqual(resumed["status"], "done", resumed["summary"])
        self.assertNotIn("budget_reason", resumed)
