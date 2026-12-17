"""仅用 ImproveCase 的临时 Git 仓库及 fake 后端。"""
import contextlib
import io
from unittest.mock import patch

from optiscout.cli import main
from optiscout.common import read, save
from optiscout.pipeline import Pipeline
from optiscout.plan import MeasurementConflict, _validate, approve_plan, plan, verify_plan_approval
from optiscout.report import text
from test_improve import ImproveCase


def metric(command, *guards):
    return dict(command=command, regex=r"(\d+)", direction="max", guards=list(guards))


class MeasureGuardTests(ImproveCase):
    def check(self, command, scope, *guards):
        doc = dict(self.script["planner"], files=["main.py"], allowed_scope=["main.py", *scope],
                   metric=metric(command, *guards))
        return _validate(doc, self.target)

    def test_c10_metric_and_each_guard(self):
        prefix = "python -B -E -S -m tests.scan_batch_checks "
        scope = ["optiscout/scan.py", "tests/scan_batch_checks.py"]
        for subcommand in ("metric", "guard", "pruning"):
            spec = metric(prefix + "metric", prefix + "guard", prefix + "pruning")
            spec.update(min_delta=999, direction="min")
            kind = "指标" if subcommand == "metric" else "Guard"
            if kind == "Guard":
                spec.update(command='python -c "print(1)"', guards=["echo ok", prefix + subcommand])
            doc = dict(self.script["planner"], files=scope, allowed_scope=scope, metric=spec)
            with self.subTest(subcommand=subcommand), self.assertRaisesRegex(
                    MeasurementConflict, kind + r"命令.*tests/scan_batch_checks\.py.*python -c"):
                _validate(doc, self.target)

    def test_live_sample_and_external_script(self):
        inline = 'python -B -c "import main; print(main.cached_square(4))"'
        self.assertEqual(self.check(inline, [], 'python -c "import main; assert main.unique([1])"'), [])
        self.assertEqual(self.check("python bench/run.py", ["src/"]), [])
        self.assertEqual(self.check("python bench/run.py main.py", ["benchmarks/"]), [])
        self.assertEqual(self.check("npm run bench", ["bench/"]), [])
        self.assertEqual(self.check("make test", ["src/"]), [])

    def test_python_options_packages_and_windows_paths(self):
        for cmd, scope in (
                (r"python bench\run.py", "BENCH/"),
                (r'py -3 -X utf8 -W ignore ".\bench dir\run.py"', "BENCH DIR/run.py"),
                ("python -m pkg", "pkg/__main__.py"),
                ("python3.12 -I -m pkg", "pkg/__init__.py"),
                ("python -Bm pkg.run", "pkg/run.py"),
                ("python -m pkg.run", "pkg/__init__.py"),
                ("python -B -- x/../main.py", "src/"),
                ('python -c "print(1)" && python main.py', "src/")):
            with self.subTest(command=cmd, scope=scope), self.assertRaises(MeasurementConflict):
                self.check(cmd, [scope])

    def test_runner_targets_and_script_configs(self):
        for cmd, scope in (
                ("pytest tests/test_x.py", "tests/"),
                (r"python -m pytest -q tests\test_x.py::TestX::test_a", "tests/test_x.py"),
                ("python -m unittest tests.test_x.TestX.test_a", "tests/test_x.py"),
                ("python -m unittest discover -s tests", "tests/test_x.py"),
                ("pytest tests", "tests/test_x.py"),
                ("node bench/run.js", "bench/run.js"),
                ("bash bench/run.sh", "bench/run.sh"),
                ("sh ./bench/run.sh", "bench/run.sh"),
                (r"pwsh -File .\bench\run.ps1", "bench/"),
                ('powershell.exe -NoProfile -File "bench dir/run.ps1"', "bench dir/"),
                (r'cmd /c "python -m tests.test_x"', "tests/test_x.py"),
                (r"cmd /c bench\run.cmd", "bench/run.cmd"),
                ("npm run bench", "package.json"),
                ("npm --prefix tools run bench", "tools/package.json"),
                ("make -f tools/bench.mk test", "tools/bench.mk"),
                ("make bench", "Makefile")):
            with self.subTest(command=cmd), self.assertRaises(MeasurementConflict):
                self.check(cmd, [scope])

    def test_runner_auto_discovery_and_conftest(self):
        # 命令里没写出路径，测试运行器也会自己找到范围内的测试文件或 conftest.py。
        for cmd, scope in (
                ("python -m pytest -q", "tests/test_new.py"),
                ("pytest -q -k slow", "tests/scan_test.py"),
                ("pytest tests/test_old.py", "tests/conftest.py"),
                ("python -m unittest", "tests/test_new.py"),
                ("python -m unittest discover", "test_new.py"),
                ('python -m unittest discover -p "test*.py"', "tests/Test_New.py"),
                ("python -m unittest -k slow", "tests/test_new.py")):
            with self.subTest(command=cmd, scope=scope), self.assertRaisesRegex(
                    MeasurementConflict, "测试运行器会自动加载.*显式写出范围外的测试路径"):
                self.check(cmd, [scope])
        # 显式只跑范围外的测试、或范围里没有测试样式的文件时照常放行。
        for cmd, scope in (
                ("python -m pytest -q tests/test_old.py", "tests/test_new.py"),
                ("python -m unittest discover -s tests", "src/test_helpers.py"),
                ("python -m unittest tests.test_old", "tests/test_new.py"),
                ("python -m pytest -q", "optiscout/scan.py")):
            with self.subTest(command=cmd, scope=scope):
                self.assertEqual(self.check(cmd, [scope]), [])
        doc = dict(self.script["planner"], files=["main.py"], allowed_scope=["main.py", "tests/test_new.py"],
                   verify_commands=["python -m pytest -q"])
        self.assertIn("测试运行器会自动加载", _validate(doc, self.target)[0])

    def test_verify_warning_markdown_cli_and_digest(self):
        target = "tests/test_x.py"
        doc = self.create(approve=False, files=[target], allowed_scope=["tests/"], allow_delete=[target],
                          verify_commands=["pytest tests/test_x.py"], warnings=["不可信的提示"])
        warning, = doc["warnings"]
        self.assertIn(target, warning)
        self.assertIn("请审查测试改动", warning)
        md = self.folder / doc["md_file"]
        self.assertIn(text(warning), md.read_text("utf8"))
        with contextlib.redirect_stdout(io.StringIO()) as stdout:
            self.assertEqual(main(["approve", str(self.folder), self.pid, "--config", str(self.config_file)]), 0)
        self.assertIn(warning, stdout.getvalue())
        self.assertTrue(verify_plan_approval(self.folder, self.pid)[0])
        path = md.with_suffix(".json")
        approved = read(path)
        approved.pop("warnings")
        save(path, **approved)
        self.assertFalse(verify_plan_approval(self.folder, self.pid)[0])
        self.assertEqual(approve_plan(self.folder, self.pid)["warnings"], [warning])
        self.assertEqual(md.read_text("utf8").count(text(warning)), 1)

    def test_approval_rechecks_edited_commands(self):
        doc = self.create(approve=False)
        md = self.folder / doc["md_file"]
        path = md.with_suffix(".json")
        save(path, **dict(doc, metric=metric("python main.py")))
        with self.assertRaisesRegex(MeasurementConflict, "main.py"):
            approve_plan(self.folder, self.pid)
        save(path, **dict(doc, verify_commands=["python main.py"]))
        approved = approve_plan(self.folder, self.pid)
        self.assertIn(text(approved["warnings"][0]), md.read_text("utf8"))
        self.assertTrue(verify_plan_approval(self.folder, self.pid)[0])

    def test_legacy_approval_keeps_digest_and_warns_in_evidence(self):
        # 模拟旧版签发的批准。此后读计划、核验账本和执行都用新版逻辑。
        with patch("optiscout.plan.measurement_issues", return_value=[]):
            doc = self.create(metric=metric("python -B main.py 1", "python -B main.py 1"))
        self.assertNotIn("warnings", doc)
        self.assertTrue(verify_plan_approval(self.folder, self.pid)[0])
        self.assertEqual(approve_plan(self.folder, self.pid), doc)
        self.cfg["improve"]["max_rounds"] = 1
        self.edits = [{"main.py": "print(2)\n"}]
        result = self.execute()
        self.assertEqual(result["status"], "done", result["summary"])
        evidence = read(self.wt.parent / "evidence.json")
        self.assertEqual(evidence["content_digest"], doc["content_digest"])
        for kind in ("指标", "Guard"):
            self.assertTrue(any(kind in w and "main.py" in w for w in evidence["warnings"]))
        self.assertIn("执行者能改评分", (self.wt.parent / "evidence.md").read_text("utf8"))
        self.assertEqual(self.execute()["warnings"], evidence["warnings"])
        md = self.folder / doc["md_file"]
        md.write_bytes(md.read_bytes() + b"\n")
        with self.assertRaises(MeasurementConflict):
            approve_plan(self.folder, self.pid)

    def test_legacy_verify_only_repeat_approval_preserves_digest(self):
        with patch("optiscout.plan.measurement_issues", return_value=[]):
            doc = self.create(verify_commands=["python -B main.py"])
        self.assertEqual(approve_plan(self.folder, self.pid), doc)
        self.assertTrue(verify_plan_approval(self.folder, self.pid)[0])

    def test_one_rewrite_with_reason(self):
        bad = dict(self.script["planner"], metric=metric("python main.py"))
        good = dict(bad, metric=metric('python -c "import main; print(1)"'))
        with patch.object(Pipeline, "model", side_effect=[bad, good]) as model:
            doc = plan(self.folder, cfg=self.cfg)
        self.assertEqual(model.call_count, 2)
        self.assertIn("main.py", model.call_args.args[1]["validation_error"])
        self.assertEqual(doc["metric"], good["metric"])
        self.assertEqual(doc["status"], "pending")

    def test_second_conflict_stops_without_a_plan(self):
        self.script["planner"]["metric"] = metric("python main.py")
        with self.assertRaisesRegex(ValueError, r"main.py.*已重写一次.*optiscout plan .*--only C02"):
            plan(self.folder, cfg=self.cfg)
        self.assertFalse((self.folder / "plans").exists())
