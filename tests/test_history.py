"""历史查询不能创建记录、调用模型、执行记录中的命令或暴露原始内容。"""
import contextlib
import io
import json
from pathlib import Path
from unittest.mock import patch

from optiscout.cli import main
from optiscout.common import save
from optiscout.records import list_runs
from test_batch2 import BatchCase


class HistoryTests(BatchCase):
    def record(self, name, n, status="done", kind="run", **options):
        folder = self.root / name
        state = dict(kind=kind, created=f"2026-01-{n:02}T09:30:00", status=status, target=str(self.target),
                     project_key="test-key", project_name="中文项目", stages={"report": {"status": "done"}})
        save(folder / "state.json", **dict(state, **options))
        save(folder / "report.json", counts={"total": n}, markdown="report-private", simulated=True)
        return folder

    def history(self, *args, code=0):
        return self.cli("history", "--config", self.config_file, *args, code=code)

    def test_empty_help_and_bad_filters_never_initialize(self):
        with patch("optiscout.cli.ensure_local_config", side_effect=AssertionError("不应初始化")):
            self.assertEqual(self.history()["data"], {"runs": [], "count": 0})
            self.assertIn("--kind", self.history("--help")["data"]["help"])
            for flag, value in [("--limit", "0"), ("--limit", "-2"), ("--limit", "x"),
                                ("--kind", "fake"), ("--status", "broken"), ("--project", "")]:
                self.assertEqual(self.history(flag, value, code=1)["status"], "failed")
        self.assertFalse(self.root.exists())

    def test_filters_before_limit_and_report_reads(self):
        self.record("older", 1, "partial", "patrol")
        self.record("winner", 2, "partial", "patrol", dry=True)
        self.record("other", 3, "partial", "patrol", project_key="other", target=str(self.work))
        self.record("completed", 4, "done", "patrol")
        self.record("scout", 5, "partial")
        self.record("_projects", 6)
        from optiscout.records import _run_document
        with patch("optiscout.records._run_document", wraps=_run_document) as opened:
            data = self.history("--status", "partial", "--project", self.target, "--kind", "patrol",
                                "--limit", "1")["data"]
        reports = [c.args[0].parent.name for c in opened.call_args_list if c.args[0].name == "report.json"]
        self.assertEqual(reports, ["winner"])
        self.assertEqual(data["count"], 1)
        row = data["runs"][0]
        self.assertEqual(row["run_id"], "winner")
        self.assertTrue(row["simulated"] and row["dry"])
        by_key = self.history("--project=test-key", "--kind=patrol")["data"]["runs"]
        self.assertEqual([r["run_id"] for r in by_key], ["completed", "winner", "older"])
        self.assertEqual(len(list_runs(self.cfg)), 5)

    def test_default_limit_and_corrupt_sibling(self):
        for i in range(1, 13):
            self.record(f"run-{i}", i)
        self.put("records/invalid/state.json", "{")
        self.record("bad-time", 1, created={"invalid": 1})
        rows = self.history()["data"]["runs"]
        self.assertEqual([r["run_id"] for r in rows], [f"run-{i}" for i in range(12, 2, -1)])
        self.assertEqual(len(list_runs(self.cfg)), 13)

    def test_readonly_and_minimal_output(self):
        folder = self.record("local", 2, "failed", stages={}, tamper_warning={"raw": "do-not-print"},
                             project_name="中文项目\x1b[31m\npassword='private-value'", dry=True,
                             progress={"label": "sensitive-progress"}, error={"message": "hidden-error"})
        original = {p: p.read_bytes() for p in folder.iterdir()}
        data = self.history()["data"]
        self.assertFalse(data["runs"][0]["has_report"])
        self.assertTrue(data["runs"][0]["tamper_warning"])
        with contextlib.redirect_stdout(io.StringIO()) as stream:
            self.assertEqual(main(["--config", str(self.config_file), "history"]), 0)
        text = stream.getvalue()
        self.assertIn("检测到改动", text)
        self.assertIn("预演", text)
        self.assertIn("失败", text)
        for fragment in ["\x1b", "report-private", "sensitive-progress", "private-value", "do-not-print", "hidden-error"]:
            self.assertNotIn(fragment, text + json.dumps(data, ensure_ascii=False))
        self.assertEqual(original, {p: p.read_bytes() for p in folder.iterdir()})

    def test_linked_files_not_read(self):
        self.record("linked-state", 1)
        self.record("linked-report", 2)
        original = Path.is_symlink
        def linked(path):
            return (path.parent.name, path.name) in {("linked-state", "state.json"),
                                                   ("linked-report", "report.json")} or original(path)
        with patch.object(Path, "is_symlink", linked):
            rows = list_runs(self.cfg)
        self.assertEqual([r["run_id"] for r in rows], ["linked-report"])
        self.assertFalse(rows[0]["has_report"])
