"""第三轮：固定预算、单项复查和基于样例的计时。使用临时项目与 fake。"""
import json
from dataclasses import replace
from unittest.mock import patch

from optiscout import benchmark
from optiscout.backends import Backend
from optiscout.common import read, save
from optiscout.pipeline import Pipeline, RunOptions
from optiscout.plan import approve_plan, plan, verify_plan_approval
from optiscout.scan import excerpts
from test_batch2 import BatchCase
from test_improve import ImproveCase


def example():
    return dict(module="main", function="unique", cases=[
        dict(args=[[3, 2, 3, 1]], repeat=500, expected=[3, 2, 1]),
        dict(args=[[]], expected=[]),
    ])


class CoverageTests(BatchCase):
    def test_spread_within_budget(self):
        files = {f"src/module{i:04}.py": "x=123\n" * 500 for i in range(1000)}
        files["z/main.py"] = "def start(): pass\n" * 150
        files["z/other.py"] = "def end(): pass\n" * 150
        box = excerpts(files, 60000)
        self.assertGreater(len(box), 200)
        self.assertIn("z/main.py", box)
        self.assertGreaterEqual(len(box["z/main.py"]), 1200)
        index = []
        indexed = excerpts(files, 60000, index=index)
        self.assertGreaterEqual(len(indexed["z/main.py"]), 1200)
        self.assertFalse(set(indexed).intersection(index))
        self.assertEqual(set(indexed).union(index), set(files))
        self.assertLessEqual(sum(len(k) + len(v) for k, v in indexed.items()) + sum(map(len, index)), 60000)
        self.assertIn("z/other.py", box)
        self.assertTrue(any(k.startswith("src/module09") for k in box))
        self.assertLessEqual(sum(len(k) + len(v) for k, v in box.items()), 60000)
        self.assertEqual(box, excerpts(dict(reversed(list(files.items()))), 60000))
        self.assertTrue(all(files[k].startswith(v) for k, v in box.items()))

    def test_tiny_budget_and_redaction(self):
        source = {"a.py": "password='sensitive-value'\nprint(1)\n", "b.py": "pass\n"}
        for size in (0, 3, 7, 12, 50, 300):
            box = excerpts(source, size)
            self.assertLessEqual(sum(len(k) + len(v) for k, v in box.items()), size)
            self.assertNotIn("sensitive", str(box))
        self.assertEqual(excerpts({"main.py": "pass\n"}, 128), {"main.py": "pass\n"})

    def test_scoped_scout_keeps_peers_and_rechecks_candidate(self):
        folder = Pipeline(self.options, self.cfg).execute()
        before = read(folder / "references.json")
        original = read(folder / "queries.json")["queries"]
        for cid in ("C02", "G01"):
            opts = RunOptions(command="scout", target=str(folder), offline=True, only=cid)
            pipe = Pipeline(opts, self.cfg)
            pipe.execute()
            self.assertEqual(pipe.budget.calls_used, 2)
            after = read(folder / "references.json")
            for key in ("competitors", "comparisons", "feature_gaps"):
                self.assertEqual(after[key], before[key])
            self.assertEqual(len(after["cards"]), 4)
            self.assertEqual([q for q in read(folder / "queries.json")["queries"] if q["target"] == "project"],
                             [q for q in original if q["target"] == "project"])
        self.cfg["search"]["project_hints"] = ["python cache"]
        changed = Pipeline(opts, self.cfg)
        changed.execute()
        self.assertGreater(changed.budget.calls_used, 2)

    def test_project_reuse_requires_intact_results_but_not_same_judge(self):
        folder = Pipeline(self.options, self.cfg).execute()
        opts = RunOptions(command="scout", target=str(folder), offline=True, only="C02")
        self.script["judge"]["_by_id"]["C02"]["reason"] = "重新核对去重顺序"
        recheck = Pipeline(opts, self.cfg)
        recheck.execute()
        self.assertEqual(recheck.budget.calls_used, 2)
        self.assertEqual(read(folder / "state.json")["model_usage"]["calls"], 2)
        refs = read(folder / "references.json")
        refs["competitors"].clear()
        save(folder / "references.json", **refs)
        retry = Pipeline(opts, self.cfg)
        retry.execute()
        self.assertGreater(retry.budget.calls_used, 2)
        self.assertTrue(read(folder / "references.json")["competitors"])

    def test_no_providers_and_zero_candidates(self):
        self.cfg["search"]["providers"] = []
        pipe = Pipeline(self.options, self.cfg)
        folder = pipe.execute()
        self.assertEqual(pipe.budget.calls_used, 2)
        self.assertEqual(read(folder / "profile.json")["excerpt_coverage"]["files"], 2)
        with patch.object(Backend, "call", side_effect=AssertionError("不需要模型")):
            Pipeline(replace(self.options, max_candidates=0), self.cfg).execute()

    def test_metric_from_examples_and_no_execution_during_planning(self):
        folder = Pipeline(self.options, self.cfg).execute()
        self.script["planner"]["python_benchmark"] = example()
        with patch("optiscout.improve.run_process", side_effect=AssertionError("未经批准不可执行")):
            doc = plan(folder, cfg=self.cfg)
        self.assertEqual(doc["metric"]["direction"], "min")
        self.assertIn("7", doc["command_notes"]["metric"])
        self.assertIn("2000 项", doc["command_notes"]["metric"])
        self.assertIn("main.unique", (folder / doc["md_file"]).read_text(encoding="utf8"))
        self.assertEqual(doc["status"], "pending")
        self.assertFalse(verify_plan_approval(folder, doc["id"])[0])
        other = plan(folder, only="C01", cfg=self.cfg)
        self.assertNotIn("metric", other)
        self.assertIn("未做原版对照", other["measurement_note"])

    def test_documented_examples_and_explicit_choices(self):
        path = self.target / "main.py"
        body = path.read_text(encoding="utf8").replace("def unique(values):", '''def unique(values):
    """Keep order.
    >>> unique([1, 2, 1])
    [1, 2]
    >>> unique([])
    []
    """''')
        path.write_text(body, encoding="utf8")
        item = self.script["analyst"]["candidates"][1]
        line = next(i for i, s in enumerate(body.splitlines(), 1) if "if value not in result:" in s)
        item["locations"] = [f"main.py:{line}"]
        folder = Pipeline(self.options, self.cfg).execute()
        doc = plan(folder, only="C02", cfg=self.cfg)
        self.assertEqual(doc["metric"]["sampling"], benchmark.SAMPLING)
        self.assertIn("[1,2,1]", doc["metric"]["command"])
        self.script["planner"]["python_benchmark"] = example()
        merged = plan(folder, only="C02", cfg=self.cfg)
        self.assertIn("补充 1 组文档样例", merged["command_notes"]["metric"])
        self.assertIn("2000 项", merged["command_notes"]["metric"])
        self.assertIn("[1,2,1]", merged["metric"]["command"])
        self.script["planner"]["python_benchmark"]["cases"][1]["expected"] = [1]
        with self.assertRaisesRegex(ValueError, "文档.*不一致"):
            plan(folder, only="C02", cfg=self.cfg)
        self.script["planner"].pop("python_benchmark")
        self.script["planner"]["measurement_reason"] = "样例太小"
        fallback = plan(folder, only="C02", cfg=self.cfg)
        self.assertNotIn("metric", fallback)
        self.assertIn("样例太小", fallback["measurement_note"])
        self.script["planner"].pop("measurement_reason")
        metric = dict(command='python -c "print(100)"', regex=r"(\d+)", direction="max")
        self.script["planner"].update(metric=metric, python_benchmark={})
        self.assertEqual(plan(folder, only="C02", cfg=self.cfg)["metric"], metric)
        metric["sampling"] = benchmark.SAMPLING
        with self.assertRaisesRegex(ValueError, "sampling"):
            plan(folder, only="C02", cfg=self.cfg)

    def test_local_assertions_only_enter_approved_command(self):
        path = self.put("project/tests/test_unique.py", """from main import unique as dedup
raise RuntimeError("planning must not import this file")
def test_order():
    assert dedup([4, 3, 4]) == [4, 3]
    assert dedup([1] * 99) == [1]
    assert dedup([123]) != []
    assert dedup([open("x")]) == []
    assert dedup([]) == []
""")
        self.put("project/tests/test_other.py", """from other import unique
def test_it():
    assert unique([7]) == [99]
""")
        self.put("project/tests/test_shadow.py", """from main import unique
def test_shadow():
    unique = lambda x: [99]
    assert unique([7]) == [99]
""")
        self.put("project/tests/test_unittest.py", """import main as app
import unittest
class Cases(unittest.TestCase):
    def test_nested(self):
        self.assertEqual(app.unique([[1], [1]]), [[1]])
""")
        folder = Pipeline(self.options, self.cfg).execute()
        self.script["planner"]["python_benchmark"] = example()
        doc = plan(folder, cfg=self.cfg)
        command = doc["metric"]["command"]
        self.assertIn("[4,3,4]", command)
        self.assertIn("[[1],[1]]", command)
        self.assertNotIn("[99]", command)
        self.assertNotIn("open(", command)
        self.assertIn("2 组项目测试", doc["command_notes"]["metric"])
        self.assertEqual(set(doc["example_sources"]), {"tests/test_unique.py", "tests/test_unittest.py"})
        self.assertNotIn("tests/test_unique.py", doc["allowed_scope"])
        self.assertIn(r"tests/test\_unique.py", (folder / doc["md_file"]).read_text(encoding="utf8"))
        prompt = next((folder / "calls").glob("*planner.prompt.md")).read_text(encoding="utf8")
        self.assertNotIn("[4, 3, 4]", prompt)
        path.write_text("pass\n", encoding="utf8")
        with self.assertRaisesRegex(ValueError, "漂移|变化"):
            approve_plan(folder, doc["id"])

    def test_test_conflict_and_drift_do_not_silently_reduce_checks(self):
        path = self.put("project/test_main.py", """from main import unique
def test_empty():
    assert unique([]) == [99]
""")
        folder = Pipeline(self.options, self.cfg).execute()
        self.script["planner"]["python_benchmark"] = example()
        with self.assertRaisesRegex(ValueError, "项目测试.*不一致"):
            plan(folder, cfg=self.cfg)
        path.write_text("pass\n", encoding="utf8")
        with self.assertRaisesRegex(ValueError, "测试文件.*变化"):
            plan(folder, cfg=self.cfg)
        self.assertFalse(list((folder / "plans").glob("*.json")))

    def test_nonliteral_doctest_does_not_erase_siblings(self):
        import ast
        node = ast.parse('''def f(x):
    """
    >>> f(0)
    0
    >>> f(complex_input())
    5
    >>> f(False)
    False
    >>> f([1, 2])
    3
    """
    return x''').body[0]
        cases = benchmark._documented_cases(node)
        self.assertEqual([repr(c["args"]) for c in cases], ["[0]", "[False]", "[[1, 2]]"])

    def test_samples_must_be_distinct_and_valid(self):
        target = {"main.unique": dict(min_args=1, max_args=1)}
        spec = example()
        spec["cases"] = [dict(args=[[1]], repeat=2, expected=[1]), dict(args=[[1, 1]], expected=[1])]
        with self.assertRaises(ValueError):
            benchmark.generate(spec, target)
        spec = example()
        spec["cases"].reverse()
        _, note = benchmark.generate(spec, target)
        self.assertIn("首个参数有 0 项", note)
        self.assertIn("最多 2000 项", note)
        self.assertIn("也参与计时", note)
        data = dict(samples_ms=[1, 2, 2, 3, 4, 4, 999], ms=3, loops=2)
        measured = benchmark.timing_result(json.dumps(data))
        self.assertEqual((measured["value"], measured["mad_ms"]), (3, 1))
        self.assertEqual(benchmark.timing_threshold(100, 1, 0), 5)
        self.assertEqual(benchmark.timing_threshold(100, 2, 4), 12)
        for invalid in (dict(ms=4), dict(loops=True), dict(samples_ms=[3]*6),
                        *(dict(samples_ms=[3]*6 + [x]) for x in (True, 0, -1, float("nan"), float("inf")))):
            with self.assertRaises(ValueError):
                benchmark.timing_result(json.dumps(dict(data, **invalid)))

    def test_short_files_reclaim_index_budget(self):
        files = {f"src/module{i:04}.py": "pass" for i in range(100)}
        index = []
        box = excerpts(files, 2100, index=index)
        self.assertEqual(box, files)
        self.assertFalse(index)

    def test_no_metric_fallback_and_bad_inputs(self):
        folder = Pipeline(self.options, self.cfg).execute()
        doc = plan(folder, cfg=self.cfg)
        self.assertNotIn("metric", doc)
        self.assertIn("未设置性能指标", doc["measurement_note"])
        for invalid in (dict(module="other"), dict(function="cached_square"),
                        dict(function="a;print(1)"), dict(cases=[]),
                        dict(cases=[dict(args=[[1]], expected=[1], repeat=999999999), example()["cases"][1]])):
            self.script["planner"]["python_benchmark"] = dict(example(), **invalid)
            with self.assertRaisesRegex(ValueError, "计时"):
                plan(folder, cfg=self.cfg)
        self.assertEqual(len(list((folder / "plans").glob("*.json"))), 1)


class TimingTests(ImproveCase):
    def faster_edit(self):
        path = self.target / "main.py"
        original = path.read_text(encoding="utf8")
        before, tail = original.split("def unique(values):")
        after = tail[tail.index("def retry"):]
        return {"main.py": before + "def unique(values):\n    return list(dict.fromkeys(values))\n\n\n" + after}

    def test_faster_correct_result_reaches_review(self):
        self.cfg["improve"]["max_rounds"] = 1
        spec = example()
        values = list(range(120))
        spec["cases"][0] = dict(args=[values], repeat=100, expected=values)
        self.create(python_benchmark=spec)
        self.edits = [self.faster_edit()]
        result = self.execute()
        self.assertEqual(result["status"], "done", result["summary"])
        self.assertEqual([len(c["samples_ms"]) for c in result["checks"] if "samples_ms" in c], [7, 7])
        self.assertTrue(result["adopt_cmd"])
        self.assertIn("本组样例", result["summary"])
        self.assertIn("%", result["summary"])
        self.assertEqual(self.calls, ["executor", "reviewer"])

    def test_documented_edge_case_blocks_wrong_replacement(self):
        self.cfg["improve"]["max_rounds"] = 1
        path = self.target / "main.py"
        doc = ('    """Keep the first occurrence.\n'
               '    >>> unique([[1], [2], [1]])\n    [[1], [2]]\n'
               '    >>> unique([])\n    []\n    """\n')
        body = path.read_text(encoding="utf8").replace("def unique(values):\n", "def unique(values):\n" + doc)
        path.write_text(body, encoding="utf8")
        self.repo("add", "main.py")
        self.base_commit()
        self.base = self.repo("rev-parse", "HEAD")
        for item in self.script["analyst"]["candidates"]:
            line = next(i for i, s in enumerate(body.splitlines(), 1) if item["evidence"] in s)
            item["locations"] = [f"main.py:{line}"]
        self.folder = Pipeline(self.options, self.cfg).execute()
        self.create(python_benchmark=example())
        self.edits = [self.faster_edit()]
        result = self.execute()
        self.assertEqual(result["status"], "failed")
        self.assertIn("嵌套列表", result["summary"])
        self.assertEqual(result["final_commit"], self.base)
        self.assertFalse(result["adopt_cmd"])
        self.assertEqual(self.calls, ["executor"])

    def test_project_assertion_rejects_shortcut_without_docstring(self):
        self.cfg["improve"]["max_rounds"] = 1
        self.put("project/tests/test_main.py",
                 "from main import unique\ndef test_nested():\n    assert unique([[1],[1]]) == [[1]]\n")
        self.repo("add", "tests/test_main.py")
        self.base_commit()
        self.base = self.repo("rev-parse", "HEAD")
        self.folder = Pipeline(self.options, self.cfg).execute()
        self.create(python_benchmark=example())
        self.edits = [self.faster_edit()]
        result = self.execute()
        self.assertEqual(result["status"], "failed", result["summary"])
        self.assertIn("嵌套列表", result["summary"])
        self.assertEqual(result["final_commit"], self.base)
        self.assertEqual(self.calls, ["executor"])
        self.assertFalse(result["adopt_cmd"])

    def test_noise_returns_to_baseline(self):
        self.cfg["improve"]["max_rounds"] = 1
        self.create(python_benchmark=example())
        self.edits = [self.faster_edit()]
        rows = [dict(value=100, mad_ms=1), dict(value=92, mad_ms=3)]
        with patch("optiscout.benchmark.timing_result", side_effect=rows):
            result = self.execute()
        self.assertEqual(result["final_commit"], self.base)
        self.assertFalse(result["rounds"][-1]["kept"])
        self.assertIn("波动", result["rounds"][-1]["reason"])
        self.assertIn("波动", result["summary"])
        self.assertEqual(result["rounds"][-1]["required_delta_ms"], 9)
        self.assertFalse(result["adopt_cmd"])

    def test_baseline_fails_before_executor_on_wrong_answer(self):
        spec = example()
        spec["cases"][0]["expected"] = [99]
        self.create(python_benchmark=spec)
        result = self.execute()
        self.assertEqual(result["status"], "failed")
        self.assertFalse(self.calls)
        self.assertIn("基线", result["summary"])
        self.assertIn("样例输出不符", result["summary"])
        self.assertIn("check-001.txt", result["summary"])

    def test_timing_samples_and_wrong_results_reverted(self):
        self.cfg["improve"]["max_rounds"] = 1
        self.create(python_benchmark=example())
        self.edits = [{"main.py": "def unique(values): return []\n"}]
        result = self.execute()
        self.assertEqual(result["status"], "failed")
        self.assertFalse(result["rounds"][-1]["kept"])
        self.assertEqual(result["final_commit"], self.base)
        self.assertIn("样例输出不符", result["summary"])
        self.assertIn("check-002.txt", result["summary"])
        self.assertEqual(len(result["checks"][0]["samples_ms"]), 7)
        self.assertFalse(result["adopt_cmd"])
