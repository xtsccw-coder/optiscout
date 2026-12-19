"""自动对照只在临时 Git 仓库中执行，模型全部由本地回放替代。"""
import json
import unittest
from unittest.mock import patch

from optiscout import differential
from optiscout.common import read, save
from optiscout.improve import adopt
from optiscout.pipeline import Pipeline
from optiscout.plan import approve_plan, plan, verify_plan_approval
from optiscout.worktree import head
from test_batch2 import BatchCase
from test_improve import ImproveCase

SOURCE = """def count_below(readings, threshold):
    count = 0
    for value in readings:
        if value >= threshold:
            break
        count += 1
    return count
"""
FIXED = """from bisect import bisect_left


def count_below(readings, threshold):
    return bisect_left(readings, threshold)
"""
WRONG = FIXED.replace("    return bisect_left", "    if threshold == 7 and len(readings) >= 3:\n"
                     "        return -1\n    return bisect_left")


def spec():
    return dict(module="readings", function="count_below", cases=[
        dict(args=[[0], 1], repeat=10000, expected=10000),
        dict(args=[[], 5], expected=0),
        dict(args=[[1, 2, 2, 3], 3], expected=3),
        dict(args=[[5], 6], expected=1),
    ])


class DifferentialTests(ImproveCase):
    def setup_readings(self, source=SOURCE, rounds=1):
        self.cfg["improve"]["max_rounds"] = rounds
        self.put("project/readings.py", source)
        self.repo("add", "readings.py")
        self.base_commit()
        self.base = head(self.target)
        item = self.script["analyst"]["candidates"][1]
        item.update(title="加快有序读数的阈值计数", locations=["readings.py:1"],
                    evidence="def count_below(readings, threshold):")
        self.script["planner"].update(files=["readings.py"], allowed_scope=["readings.py"])
        self.folder = Pipeline(self.options, self.cfg).execute()

    def test_hidden_threshold_is_reverted_without_review(self):
        self.setup_readings()
        self.create(python_benchmark=spec())
        self.edits = [{"readings.py": WRONG}]
        result = self.execute()
        self.assertEqual(result["status"], "failed", result["summary"])
        self.assertEqual(self.calls, ["executor"])
        self.assertEqual(result["final_commit"], self.base)
        self.assertFalse(result["adopt_cmd"])
        self.assertIn("原版", result["summary"])
        self.assertIn("改版", result["summary"])
        self.assertIn("-1", result["summary"])
        check = result["checks"][-1]["comparison"]
        self.assertEqual(check["status"], "different")
        self.assertGreater(check["differences"], 0)
        self.assertEqual(check["example"]["args"][1], 7)
        self.assertGreaterEqual(len(check["example"]["args"][0]), 3)
        self.assertFalse(result["checks"][-1]["ok"])
        self.assertIn("原版", (self.wt.parent / "evidence.md").read_text(encoding="utf8"))
        log = (self.wt.parent / result["checks"][-1]["output"]).read_text(encoding="utf8")
        self.assertEqual(json.loads(log.splitlines()[-1])[1], 7)
        self.assertNotIn("位置参数（JSON）", result["checks"][-1]["summary"])
        self.assertEqual((self.target / "readings.py").read_text(encoding="utf8"), SOURCE)

    def test_large_input_regression_is_reverted_with_a_replayable_example(self):
        self.setup_readings()
        doc = self.create(python_compare=dict(module="readings", function="count_below",
                                             inputs=[[[1], 1], [[1, 2], 3]]))
        self.edits = [{"readings.py": FIXED.replace("return bisect_left",
                                                  "return -1 if len(readings) > 1000 else bisect_left")}]
        result = self.execute()
        self.assertEqual(result["status"], "failed", result["summary"])
        self.assertFalse(result["adopt_cmd"])
        self.assertEqual(result["final_commit"], self.base)
        self.assertEqual(self.calls, ["executor"])
        check = result["checks"][-1]
        self.assertEqual(check["comparison"]["status"], "different")
        actual = json.loads((self.wt.parent / check["output"]).read_text(encoding="utf8").splitlines()[-1])
        # 不再额外执行项目。选已失败的样例中最短的那组，便于定位边界。
        self.assertEqual(len(actual[0]), 1001)
        self.assertIn(f"{len(actual[0])} 项", check["summary"])
        self.assertIn("4097 项", (self.folder / doc["md_file"]).read_text(encoding="utf8"))

    def test_same_exceptions_are_reported_separately_from_normal_returns(self):
        guard = "    if not readings: raise ValueError('local only')\n"
        self.setup_readings(SOURCE.replace("    count = 0", guard + "    count = 0"))
        self.create(python_compare=dict(module="readings", function="count_below",
                                        inputs=[[[1], 1], [[], 3]]))
        self.edits = [{"readings.py": FIXED.replace("    return", guard + "    return")}]
        result = self.execute()
        self.assertEqual(result["status"], "done", result["summary"])
        check = result["checks"][-1]["comparison"]
        self.assertGreater(check["exceptions"], 0)
        self.assertIn(f"{check['count'] - check['exceptions']} 组返回值一致", result["summary"])
        self.assertIn(f"{check['exceptions']} 组异常类型一致", result["summary"])
        self.assertNotIn("local only", result["summary"])

    def test_count_link_and_exact_boundary_are_checked_before_review(self):
        source = ("def count_below(readings, threshold):\n"
                  "    if len(readings) != threshold: raise ValueError()\n"
                  "    return sum(readings)\n")
        self.setup_readings(source)
        self.create(python_compare=dict(module="readings", function="count_below",
                                        inputs=[[[1, 3, 5], 3], [[7], 1]]))
        self.edits = [{"readings.py": source.replace("return sum", "return -1 if threshold == 1001 else sum")}]
        result = self.execute()
        self.assertEqual(result["status"], "failed", result["summary"])
        self.assertEqual(result["final_commit"], self.base)
        self.assertEqual(self.calls, ["executor"])
        self.assertFalse(result["adopt_cmd"])
        failure = result["checks"][-1]
        self.assertEqual(failure["comparison"]["status"], "different")
        log = (self.wt.parent / failure["output"]).read_text(encoding="utf8")
        sequence, length = json.loads(log.splitlines()[-1])
        self.assertEqual((len(sequence), length), (1001, 1001))
        self.assertEqual((self.target / "readings.py").read_text(encoding="utf8"), source)

    def test_replacing_copy_with_original_cannot_be_adopted(self):
        source = "def count_below(readings, threshold):\n    return readings.copy()\n"
        self.setup_readings(source)
        self.create(python_compare=dict(module="readings", function="count_below",
                                        inputs=[[[1, 3], 1], [[], 3]]))
        self.edits = [{"readings.py": source.replace("readings.copy()", "readings")}]
        result = self.execute()
        self.assertEqual(result["status"], "failed", result["summary"])
        self.assertFalse(result["adopt_cmd"])
        self.assertEqual(self.calls, ["executor"])
        self.assertEqual(result["final_commit"], self.base)
        self.assertIn("共享关系", result["summary"])
        self.assertIn("共享关系", (self.wt.parent / "evidence.md").read_text(encoding="utf8"))

    def test_normal_input_length_is_not_the_largest_rejected_call(self):
        source = ("def count_below(readings, threshold):\n"
                  "    if len(readings) > 3: raise ValueError('internal detail')\n"
                  "    return sum(readings)\n")
        self.setup_readings(source)
        self.create(python_compare=dict(module="readings", function="count_below",
                                        inputs=[[[1, 2, 3], 2], [[], 1]]))
        self.edits = [{"readings.py": source.replace("sum(readings)", "sum(x for x in readings)")}]
        result = self.execute()
        self.assertEqual(result["status"], "done", result["summary"])
        for check in result["checks"]:
            if "comparison" in check:
                self.assertEqual(check["comparison"]["normal_max_lengths"], {"list": 3})
                self.assertIn("正常返回的列表输入最长 3 项", check["summary"])
        self.assertIn("正常返回的列表输入最长 3 项", result["summary"])
        self.assertIn("正常返回的列表输入最长 3 项", (self.wt.parent / "evidence.md").read_text(encoding="utf8"))
        self.assertNotIn("internal detail", result["summary"])

    def test_baseline_is_checked_once_and_reused_after_pause(self):
        self.setup_readings()
        doc = self.create(python_benchmark=spec())
        self.assertIn("原版对照", (self.folder / doc["md_file"]).read_text(encoding="utf8"))
        pause = self.execute(max_calls=0)
        self.assertEqual(pause["status"], "partial")
        self.assertFalse(self.calls)
        self.assertEqual(pause["checks"][0]["comparison"]["status"], "baseline")
        self.edits = [{"readings.py": FIXED}]
        result = self.execute()
        self.assertEqual(result["status"], "done", result["summary"])
        self.assertEqual([c["comparison"]["status"] for c in result["checks"]], ["baseline", "matched"])
        self.assertNotIn("100.0%", result["summary"])
        self.assertIn("原版对照", result["summary"])
        self.assertTrue(result["adopt_cmd"])
        delivered = adopt(self.folder, self.pid, cfg=self.cfg)
        self.assertEqual(delivered["status"], "adopted")
        self.assertEqual((self.target / "readings.py").read_text(encoding="utf8"), FIXED)

    def test_failed_first_round_never_becomes_next_baseline(self):
        self.setup_readings(rounds=2)
        self.create(python_benchmark=spec())
        self.edits = [{"readings.py": WRONG}, {"readings.py": FIXED}]
        result = self.execute()
        self.assertEqual(result["status"], "done", result["summary"])
        self.assertEqual([r["kept"] for r in result["rounds"]], [True, False, True])
        self.assertEqual([c["comparison"]["status"] for c in result["checks"]],
                         ["baseline", "different", "matched"])
        prompts = sorted((self.wt.parent / "calls").glob("*executor.prompt.md"))
        self.assertEqual(len(prompts), 2)
        self.assertIn("原版对照发现", prompts[-1].read_text(encoding="utf8"))
        self.assertIn("改版 -1", prompts[-1].read_text(encoding="utf8"))
        self.assertEqual(self.calls, ["executor", "executor", "reviewer"])

    def test_unstable_original_blocks_executor(self):
        source = SOURCE.replace("    count = 0", "    if threshold == 7:\n"
                                 "        return next(counter)\n    count = 0") + "\ncounter = iter(range(999))\n"
        self.setup_readings(source)
        self.create(python_benchmark=spec())
        result = self.execute()
        self.assertEqual(result["status"], "failed", result["summary"])
        self.assertFalse(self.calls)
        self.assertIn("两次结果不一致", result["summary"])
        self.assertFalse(result["adopt_cmd"])

    def test_baseline_file_change_stops_resume(self):
        self.setup_readings()
        self.create(python_benchmark=spec())
        self.assertEqual(self.execute(max_calls=0)["status"], "partial")
        path = self.wt.parent / "comparison-baseline.json"
        saved = read(path)
        saved["rows"].pop()
        save(path, **saved)
        with self.assertRaisesRegex(ValueError, "原版对照记录"):
            self.execute()
        self.assertFalse(self.calls)

    def test_adopt_refuses_missing_result_even_after_squash(self):
        self.setup_readings()
        self.create(python_benchmark=spec())
        self.edits = [{"readings.py": FIXED}]
        result = self.execute()
        self.assertEqual(result["status"], "done")
        path = self.wt.parent / "evidence.json"
        saved = read(path)
        saved["checks"][-1].pop("comparison")
        save(path, **saved)
        with self.assertRaisesRegex(ValueError, "原版对照证据"):
            adopt(self.folder, self.pid, cfg=self.cfg)
        self.assertEqual(head(self.target), self.base)

    def test_custom_metric_is_also_gated_when_explicit(self):
        self.setup_readings()
        metric = dict(command='python -B -c "print(100)"', regex=r"(\d+)", direction="min")
        compare = dict(module="readings", function="count_below", inputs=[[[2, 3, 9], 2], [[], 1]])
        self.create(metric=metric, python_compare=compare)
        self.edits = [{"readings.py": WRONG}]
        result = self.execute()
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["checks"][-1]["comparison"]["status"], "different")
        self.assertEqual(result["final_commit"], self.base)
        self.assertIn("改版 -1", result["summary"])

    def test_library_replacement_without_timing_still_compares(self):
        self.setup_readings()
        self.script["analyst"]["candidates"][1]["category"] = "reinvented_wheel"
        self.folder = Pipeline(self.options, self.cfg).execute()
        compare = dict(module="readings", function="count_below", inputs=[[[1, 2, 3], 2], [[], 4]])
        doc = self.create(python_compare=compare)
        self.assertNotIn("metric", doc)
        self.assertIn("不能据此认定提速", doc["measurement_note"])
        self.edits = [{"readings.py": FIXED}]
        result = self.execute()
        self.assertEqual(result["status"], "done", result["summary"])
        self.assertNotIn("%", result["summary"])
        self.assertIn("原版对照", result["summary"])
        self.assertEqual([c["kind"] for c in result["checks"]], ["comparison", "comparison"])
        self.assertTrue(all(r["metric"] is None for r in result["rounds"]))
        self.assertTrue(result["adopt_cmd"])
        self.assertEqual(adopt(self.folder, self.pid, cfg=self.cfg)["status"], "adopted")

    def test_without_timing_wrong_result_is_never_accepted(self):
        self.setup_readings()
        self.create(python_compare=dict(module="readings", function="count_below",
                                        inputs=[[[1, 2, 3], 2], [[], 4]]),
                    verify_commands=['python -B -c "print(1)"'])
        self.edits = [{"readings.py": WRONG}]
        result = self.execute()
        self.assertEqual(result["status"], "failed", result["summary"])
        self.assertFalse(result["adopt_cmd"])
        self.assertEqual(result["verification"], "已回退，仅原版通过验证")
        self.assertEqual(self.calls, ["executor"])
        self.assertEqual(self.base, result["final_commit"])
        self.assertIn("改版 -1", result["summary"])

    def test_library_swap_losing_nested_inputs_is_reverted_by_project_example(self):
        self.put("project/test_main.py", """from main import unique
def test_nested():
    assert unique([[1], [1], [2]]) == [[1], [2]]
""")
        self.repo("add", "test_main.py")
        self.base_commit()
        self.base = head(self.target)
        self.script["analyst"]["candidates"][1]["category"] = "reinvented_wheel"
        self.folder = Pipeline(self.options, self.cfg).execute()
        doc = self.create(python_compare=dict(module="main", function="unique", inputs=[[[3, 1, 3]], [[]]]),
                          verify_commands=[])
        self.assertIn([[[1], [1], [2]]], doc["comparison"]["seeds"])
        self.edits = [{"main.py": "def unique(values):\n    return list(dict.fromkeys(values))\n"}]
        result = self.execute()
        self.assertEqual(result["status"], "failed", result["summary"])
        self.assertEqual(self.calls, ["executor"])
        self.assertEqual(result["final_commit"], self.base)
        self.assertFalse(result["adopt_cmd"])
        self.assertIn("改版 抛出异常", result["summary"])

    def test_user_can_disable_only_before_approval(self):
        self.setup_readings()
        self.cfg["improve"]["comparison_cases"] = 32
        doc = self.create(python_benchmark=spec())
        self.assertEqual(doc["comparison"]["count"], 32)
        self.cfg["improve"]["comparison_cases"] = 0
        self.edits = [{"readings.py": FIXED}]
        result = self.execute()
        self.assertEqual(result["checks"][0]["comparison"]["count"], 32)
        self.assertEqual(result["status"], "done")
        other = self.create(approve=False, python_benchmark=spec())
        self.assertNotIn("comparison", other)
        self.assertIn("关闭", other["command_notes"]["metric"])

    def test_changed_input_manifest_cannot_be_silently_approved(self):
        self.setup_readings()
        with patch("optiscout.differential.run_process", side_effect=AssertionError("审批前禁止执行")):
            doc = self.create(approve=False, python_benchmark=spec())
            self.assertFalse(verify_plan_approval(self.folder, self.pid)[0])
            path = self.folder / "plans" / (self.pid + ".json")
            doc["comparison"]["count"] += 1
            save(path, **doc)
            with self.assertRaisesRegex(ValueError, "原版对照"):
                approve_plan(self.folder, self.pid)
        self.assertFalse(self.calls)


class ComparisonPlanTests(BatchCase):
    def test_library_plan_never_hides_missing_comparison(self):
        self.script["analyst"]["candidates"][1]["category"] = "reinvented_wheel"
        folder = Pipeline(self.options, self.cfg).execute()
        reply = dict(self.script["planner"], measurement_reason="只考虑简化维护")
        with patch.object(Pipeline, "model", return_value=reply) as model:
            doc = plan(folder, cfg=self.cfg)
            self.assertEqual(model.call_count, 1)
            self.assertEqual(model.call_args.args[1]["comparison_cases"], 256)
            self.assertIn("main.unique", model.call_args.args[1]["comparison_targets"])
        self.assertNotIn("comparison", doc)
        self.assertIn("未做原版对照", doc["measurement_note"])
        self.assertIn("未做原版对照", (folder / doc["md_file"]).read_text(encoding="utf8"))
        reply["comparison_reason"] = "依赖全局缓存"
        with patch.object(Pipeline, "model", return_value=reply):
            doc = plan(folder, cfg=self.cfg)
        self.assertIn("依赖全局缓存", doc["measurement_note"])
        self.cfg["improve"]["comparison_cases"] = 0
        with patch.object(Pipeline, "model", return_value=reply) as model:
            doc = plan(folder, cfg=self.cfg)
            self.assertEqual(model.call_args.args[1]["comparison_cases"], 0)
        self.assertIn("关闭", doc["measurement_note"])
        self.assertNotIn("依赖全局缓存", doc["measurement_note"])

    def test_explicit_comparison_uses_local_tests_without_running_them(self):
        path = self.put("project/tests/test_unique.py", """from main import unique
raise RuntimeError('do not import')
def test_nested():
    assert unique([[5], [5]]) == [[5]]
    assert unique([2, 1, 2]) == [2, 1]
""")
        folder = Pipeline(self.options, self.cfg).execute()
        self.script["planner"]["python_compare"] = dict(module="main", function="unique",
                                                       inputs=[[[2, 1, 2]], [[]]])
        with patch("optiscout.differential.run_process", side_effect=AssertionError("审批前禁止执行")):
            doc = plan(folder, cfg=self.cfg)
        self.assertNotIn("metric", doc)
        self.assertEqual(doc["comparison"]["seeds"], [[[2, 1, 2]], [[]], [[[5], [5]]]])
        self.assertEqual(list(doc["example_sources"]), ["tests/test_unique.py"])
        self.assertIn(r"tests/test\_unique.py", (folder / doc["md_file"]).read_text(encoding="utf8"))
        self.assertNotIn("tests/test_unique.py", doc["allowed_scope"])
        message = next((folder / "calls").glob("*planner.prompt.md")).read_text(encoding="utf8")
        self.assertNotIn("[[5], [5]]", message)
        path.write_text("pass\n", encoding="utf8")
        with self.assertRaisesRegex(ValueError, "漂移|变化"):
            approve_plan(folder, doc["id"])

    def test_side_effect_reason_prevents_doctest_fallback(self):
        from optiscout.plan import _planner_doc
        targets = {"main.unique": dict(min_args=1, max_args=1, examples=[
            dict(args=[[1, 1]], expected=[1]), dict(args=[[]], expected=[])])}
        reply = dict(self.script["planner"], comparison_reason="导入时会写文件")
        def build():
            return _planner_doc(reply, self.target, timing_targets=targets, comparison_targets=targets)
        doc = build()
        self.assertNotIn("comparison", doc)
        self.assertNotIn("metric", doc)
        self.assertIn("导入时会写文件", doc["measurement_note"])
        reply["python_compare"] = dict(module="main", function="unique", inputs=[[[2]], [[]]])
        with self.assertRaisesRegex(ValueError, "comparison_reason"):
            build()
        reply.pop("comparison_reason")
        self.assertEqual(build()["comparison"]["seeds"], [[[2]], [[]], [[1, 1]]])
        reply["python_compare"]["inputs"] = [[[2]], [[2]]]
        with self.assertRaisesRegex(ValueError, "不同"):
            build()

    def test_multiline_command_one_clean_rewrite(self):
        folder = Pipeline(self.options, self.cfg).execute()
        good = self.script["planner"]
        invalid = dict(good, verify_commands=['python -B -c "internal_marker = 1\nprint(1)"'])
        self.cfg["json_repair_retry"] = True
        with patch.object(Pipeline, "model", side_effect=[invalid, good]) as model:
            doc = plan(folder, cfg=self.cfg)
            self.assertEqual(model.call_count, 2)
            self.assertIn("单行", model.call_args.args[1]["validation_error"])
            self.assertNotIn("internal_marker", str(model.call_args.args[1]))
            self.assertEqual(doc["status"], "pending")
        with patch.object(Pipeline, "model", return_value=invalid) as model:
            with self.assertRaisesRegex(ValueError, "已重写一次"):
                plan(folder, cfg=self.cfg)
            self.assertEqual(model.call_count, 2)
        self.cfg["json_repair_retry"] = False
        with patch.object(Pipeline, "model", return_value=invalid) as model:
            with self.assertRaisesRegex(ValueError, "单行"):
                plan(folder, cfg=self.cfg)
            self.assertEqual(model.call_count, 1)

    def test_removing_comparison_from_pending_json_is_detected(self):
        folder = Pipeline(self.options, self.cfg).execute()
        self.script["planner"]["python_compare"] = dict(module="main", function="unique",
                                                         inputs=[[[1, 1]], [[]]])
        doc = plan(folder, cfg=self.cfg)
        doc.pop("comparison")
        save(folder / "plans" / (doc["id"] + ".json"), **doc)
        with self.assertRaisesRegex(ValueError, "对照清单"):
            approve_plan(folder, doc["id"])

    def test_manual_metric_never_accepts_untrusted_runner_or_wrong_target(self):
        folder = Pipeline(self.options, self.cfg).execute()
        metric = dict(command='python -B -c "print(1)"', regex=r"(\d+)", direction="min")
        base = dict(self.script["planner"], metric=metric)
        wrong = dict(module="main", function="cached_square", inputs=[[1], [2]])
        for item in (dict(base, metric=dict(metric, comparison={})), dict(base, python_compare=wrong),
                     dict(base, python_compare=dict(wrong, function="unique", inputs=[[{}], [[]]]))):
            with patch.object(Pipeline, "model", return_value=item), self.assertRaises(ValueError):
                plan(folder, cfg=self.cfg)
        with patch.object(Pipeline, "model", return_value=base):
            self.assertEqual(plan(folder, cfg=self.cfg)["metric"], metric)


class ProbeTests(unittest.TestCase):
    def test_mutable_sharing_in_returns_and_inputs(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from optiscout.worktree import local_env
        with TemporaryDirectory() as temp:
            path = Path(temp) / "alias_demo.py"
            spec = differential.build("alias_demo", "f", [[[[1], [2]]], [[[3]]], [[[1], [1]]]], 8)

            def run(expr, baseline=None):
                path.write_text("def f(xs):\n    return " + expr + "\n", encoding="utf8")
                return differential.compare(spec, temp, local_env(), 10, baseline)

            for original, same, changed in (
                ("xs[:]", "list(xs)", "xs"),
                ("xs", "xs", "list(xs)"),
                ("[row[:] for row in xs]", "[list(row) for row in xs]", "list(xs)"),
                ("[[], []]", "[list(), list()]", "[[]] * 2"),
                ("({}, {})", "(dict(), dict())", "({},) * 2"),
                ("{'hidden': xs}", "dict(hidden=xs)", "dict(hidden=xs[:])"),
                ("[xs[0], xs[1]] if len(xs)>1 and xs[0]==xs[1] else []",
                 "xs[:2] if len(xs)>1 and xs[0]==xs[1] else []",
                 "[xs[1], xs[0]] if len(xs)>1 and xs[0]==xs[1] else []"),
            ):
                with self.subTest(original=original):
                    base, rows = run(original)
                    self.assertEqual(base["status"], "baseline")
                    self.assertNotIn("hidden", str(rows))
                    self.assertEqual(run(same, rows)[0]["status"], "matched")
                    check, _ = run(changed, rows)
                    self.assertEqual(check["status"], "different", check)
                    self.assertIn("共享关系", check["reason"])
                    self.assertNotIn("hidden", str(check))
            for changed in ("xs.append([]) or xs", "xs.__setitem__(0, xs[0][:]) or xs"):
                item, _ = run(changed)
                self.assertEqual(item["status"], "unstable", item)
                self.assertIn("改动了输入", item["reason"])

    def test_dict_iteration_order_and_immutable_values(self):
        from optiscout._compare_worker import observe
        self.assertNotEqual(observe(lambda: dict(a=1, b=2), []), observe(lambda: dict(b=2, a=1), []))
        self.assertEqual(observe(lambda: ("x" * 400,) * 2, []),
                         observe(lambda: tuple("x"*400 for _ in range(2)), []))
        self.assertNotEqual(observe(lambda: [1], []), observe(lambda: [True], []))

    def test_generation_is_bounded_deterministic_and_ordered(self):
        seeds = [[[], 1], [[1, 2, 3], 3], [[0, 0, 0, 0], -2]]
        cases = differential.inputs(seeds, 128)
        self.assertEqual(cases, differential.inputs(json.loads(json.dumps(seeds)), 128))
        self.assertEqual(len(cases), 128)
        self.assertEqual(len({repr(c) for c in cases}), len(cases))
        self.assertTrue(all(seq == sorted(seq) for seq, value in cases))
        self.assertTrue(any(value == 7 and len(seq) >= 3 for seq, value in cases))
        self.assertTrue(any(len(seq) >= 128 for seq, value in cases))
        self.assertIsNone(differential.build("a", "b", seeds, 0))
        for limit in (True, -1, 513, 1.2):
            with self.assertRaises(ValueError):
                differential.build("a", "b", seeds, limit)
        for module, fn in (("foo/../../x", "f"), ("foo", "b()"), ("class", "f")):
            with self.assertRaises(ValueError):
                differential.build(module, fn, seeds)

    def test_seed_values_define_boundaries_for_large_and_negative_numbers(self):
        seq = [100, 200, 300, 400]
        cases = differential.inputs([[seq, 150], [[], 1000]], 256)
        same = {x for values, x in cases if values == seq}
        self.assertTrue({v + d for v in seq for d in (-1, 0, 1)} <= same)
        seq = [-3, -9, -10]
        cases = differential.inputs([[seq, 11]], 256)
        self.assertTrue(all(xs == sorted(xs, reverse=True) for xs, x in cases))
        self.assertTrue({-9, -10, -11} <= {x for xs, x in cases if xs == seq})
        seq = [10**9, 10**12, 10**15]
        cases = differential.inputs([[seq, 500000]], 256)
        same = {x for xs, x in cases if xs == seq}
        self.assertTrue({10**9 - 1, 10**9, 10**9 + 1, 10**12, 10**15 - 1, 10**15} <= same)
        self.assertLessEqual(max(same), 10**15)

    def test_observed_behaviour_and_privacy(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        import os
        with TemporaryDirectory() as temp:
            path = Path(temp) / "probe.py"
            def run(body, results=None):
                path.write_text("def f(xs, n):\n    print('do not record')\n" + body, encoding="utf8")
                return differential.compare(specification, temp, os.environ.copy(), 10, results)
            specification = differential.build("probe", "f", [[[1, 2, 3], 3], [[], 0]], 48)
            initial = "    if not xs: raise ValueError('private message')\n    return n\n"
            base, rows = run(initial)
            self.assertEqual(base["status"], "baseline")
            self.assertGreater(base["exceptions"], 0)
            self.assertNotIn("private message", str(rows))
            same, _ = run(initial.replace("private message", "other"), rows)
            self.assertEqual(same["status"], "matched")
            for changed in [initial.replace("ValueError", "TypeError"), initial.replace("return n", "return float(n)"),
                            "    return 'arbitrary private output'\n", "    return [n]\n"]:
                item, _ = run(changed, rows)
                self.assertEqual(item["status"], "different")
                self.assertNotIn("private", str(item))
                self.assertNotIn("do not record", str(item))
            for changed in ["    xs.append(n)\n    return n\n", "    return object()\n",
                            "    return float('nan')\n", "    raise KeyError('secret')\n"]:
                item, _ = run(changed)
                self.assertNotIn(item["status"], {"matched", "baseline"})
                self.assertNotIn("secret", str(item))
                if "object()" in changed or "nan" in changed:
                    self.assertEqual(item["status"], "invalid")
                    self.assertIn("超出对照范围", item["reason"])
                    self.assertNotIn("副作用", item["reason"])

    def test_chunk_edges_and_replay_are_reproducible(self):
        cmp = differential.build("sample", "length", [[[42]], [[1, 2]]])
        rows = differential.inputs(cmp["seeds"], cmp["limit"])
        sizes = {len(seq) for seq, in rows}
        for n in (8, 16, 32, 64, 128, 256, 512, 1000, 1024, 2048, 4096):
            self.assertTrue({n - 1, n, n + 1} <= sizes)
        i = next(i for i, args in enumerate(rows, 1) if len(args[0]) == 257)
        text = differential.replay_input(cmp, {"example": {"index": i}})
        self.assertEqual(json.loads(text.splitlines()[-1]), rows[i-1])
        for index in (True, None, 0, -1, len(rows)+1):
            self.assertEqual(differential.replay_input(cmp, {"example": {"index": index}}), "")

    def test_many_seeds_keep_both_large_and_small_inputs(self):
        seeds = [[list(range(i)), i] for i in range(1, 19)]
        rows = differential.inputs(seeds, 256)
        self.assertEqual(rows[:len(seeds)], seeds)
        self.assertEqual(len(rows), 256)
        self.assertTrue(all(xs == sorted(xs) for xs, _ in rows))
        sizes = {len(xs) for xs, _ in rows}
        for n in (128, 256, 512, 1000, 1024, 2048, 4096):
            self.assertTrue({n - 1, n, n + 1} <= sizes)
        self.assertEqual(differential.inputs(seeds, 3), seeds[:3])
        self.assertLessEqual(sum(len(json.dumps(row, separators=(",", ":"))) for row in rows), 256000)

    def test_length_probes_expand_multiple_sequence_arguments_together(self):
        seeds = [[[1, 2], [3, 4]], [[5], [6]]]
        rows = differential.inputs(seeds, 256)
        paired = {len(left) for left, right in rows if len(left) == len(right)}
        for n in (8, 128, 512, 999, 1000, 1001, 1024, 2047, 2048, 2049, 4096, 4097):
            self.assertIn(n, paired)
        self.assertGreaterEqual(max(paired), 4096)
        self.assertTrue(any(len(a) == 1001 and len(b) < 10 for a, b in rows))
        self.assertTrue(any(len(b) == 1001 and len(a) < 10 for a, b in rows))

    def test_sequence_lengths_and_integer_counts_follow_confirmed_examples(self):
        for seeds in ([[[1, 3, 5], 3], [[7], 1]], [[[], 0], [[1, 2], 2]],
                      [["中国", 2], ["北", 1]]):
            rows = differential.inputs(seeds, 256)
            valid = {n for seq, n in rows if len(seq) == n}
            self.assertTrue({999, 1000, 1001, 2049} <= valid, valid)
            self.assertTrue(any(len(seq) == 1001 and n < 10 for seq, n in rows))
            self.assertLessEqual(sum(len(json.dumps(row, separators=(",", ":"))) for row in rows), 256000)
        # 一次巧合、布尔标志或有反例的数字都不能作为数量同步扩大。
        for seeds in ([[[9], 1], [[8], 1]], [[[1], 1], [[1, 2], 3]], [[[1], True], [[], False]]):
            rows = differential.inputs(seeds, 256)
            self.assertFalse(any(n == len(xs) > 256 for xs, n in rows))
            self.assertTrue(any(len(xs) > 1000 for xs, n in rows))

    def test_linked_inputs_cover_mixed_sequences_and_independent_columns(self):
        triples = [[[1, 2], [3, 4], 2], [[1], [4], 1]]
        rows = differential.inputs(triples, 256)
        self.assertTrue(any(len(a) == len(b) == n == 1001 for a, b, n in rows))
        self.assertEqual(rows, differential.inputs(triples, 256))
        rows = differential.inputs([["ab", [2, 3]], ["c", [7]]], 256)
        self.assertTrue(any(len(s) == len(xs) == 1001 for s, xs in rows))
        rows = differential.inputs([[[1, 2], 42, 2], [[3], 43, 1]], 256)
        self.assertTrue(any(len(a) == n == 2049 and v in (42, 43) for a, v, n in rows))

    def test_multiple_long_arguments_remain_comparable(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        import os
        with TemporaryDirectory() as temp:
            path = Path(temp) / "probe.py"
            spec = differential.build("probe", "f", [[[1, 2], [3, 4]], [[5], [6]]], 256)
            path.write_text("def f(left, right):\n    if len(left) != len(right): raise ValueError()\n    return sum(left) + sum(right)\n", encoding="utf8")
            baseline, rows = differential.compare(spec, temp, os.environ.copy(), 10)
            self.assertEqual(baseline["status"], "baseline", baseline)
            cases = differential.inputs(spec["seeds"], spec["limit"])
            self.assertEqual(baseline["exceptions"], sum(len(a) != len(b) for a, b in cases))
            self.assertTrue(any(len(a) == len(b) >= 4096 for a, b in cases))
            path.write_text("def f(left, right):\n    if len(left) != len(right): raise ValueError()\n"
                            "    return -1 if len(right) == 1001 else sum(left) + sum(right)\n", encoding="utf8")
            bad, _ = differential.compare(spec, temp, os.environ.copy(), 10, rows)
            self.assertEqual(bad["status"], "different", bad)
            self.assertEqual([len(v) for v in cases[bad["example"]["index"] - 1]], [1001, 1001])

    def test_large_probes_are_bounded_and_report_actual_lengths(self):
        seeds = [[[1], "中文"], [[42], "甲"]]
        spec = differential.build("probe", "f", seeds)
        rows = differential.inputs(seeds, spec["limit"])
        self.assertTrue(all(xs == sorted(xs) for xs, _ in rows))
        self.assertEqual(max(len(xs) for xs, _ in rows), 4097)
        self.assertEqual(max(len(text) for _, text in rows), 2049)
        self.assertIn("4097 项", differential.note(spec))
        self.assertIn("2049 个字符", differential.note(spec))
        self.assertLessEqual(sum(len(json.dumps(row, separators=(",", ":"))) for row in rows), 256000)
        tiny = differential.build("probe", "f", seeds, 2)
        self.assertNotIn("2049", differential.note(tiny))
        self.assertIn("1 项", differential.note(tiny))
        self.assertEqual(differential.inputs(seeds, 2), seeds)
        with self.assertRaisesRegex(ValueError, "重新定方案"):
            differential.validate(dict(spec, max_lengths={"list": 5}))
        with self.assertRaisesRegex(ValueError, "重新定方案"):
            differential.validate(dict(spec, version="python_boundary_v1"))
        with self.assertRaisesRegex(ValueError, "重新定方案"):
            differential.validate(dict(spec, version="python_boundary_v2"))
        nested = differential.inputs([[[[1, 2]]]], 256)
        self.assertLessEqual(max(len(xs) for xs, in nested), 257)

    def test_invalid_response_cannot_pass(self):
        from optiscout.winutil import ProcResult
        suite = differential.build("probe", "f", [[0], [1]], 2)
        for data in ("[]", "not-json", '[["int","bad",1,""],["int","bad",2,""]]', "[null, null]",
                     json.dumps([["int", "a"*64, 1, "a"*64]]*2),
                     json.dumps([["list", "a"*64, None, "text"]]*2),
                     json.dumps([["list", "a"*64, None]]*2)):
            with patch("optiscout.differential.run_process", return_value=ProcResult(0, data, "", False, 0)):
                check, rows = differential.compare(suite, ".", {}, 10)
            self.assertEqual(check["status"], "invalid")
            self.assertIsNone(rows)
        with patch("optiscout.differential.run_process", return_value=ProcResult(-1, "", "", True, 0)):
            check, _ = differential.compare(suite, ".", {}, 10)
        self.assertIn("超时", check["reason"])
