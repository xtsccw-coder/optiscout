import contextlib
import io
import json
import shutil
import tempfile
from pathlib import Path
from unittest.mock import patch

from optiscout.backends import Result
from optiscout.cli import main
from optiscout.common import ID_RE, ROOT, read
from optiscout.pipeline import BudgetExceeded, Pipeline, RunOptions, list_runs, load_run_state, read_events, run_pipeline
from optiscout.winutil import ProcResult
from optiscout.records import _reverse_lines, recent_events
from test_core import FIX, LocalCase


class ContractReview(LocalCase):
    def setUp(self):
        super().setUp()
        self.target = self.work / "project"
        shutil.copytree(FIX / "sample_project", self.target)
        self.folder = self.work / "records" / "one"
        self.cfg["record_root"] = str(self.folder.parent)
        self.options = RunOptions(target=str(self.target), run_dir=str(self.folder), offline=True)
        self.script = self.cfg["backends"]["fake"]["script"]
        for name in ("optiscout.search.get_json", "optiscout.search.run_process",
                     "optiscout.backends.run_process", "optiscout.backends.magpie"):
            obj = patch(name, side_effect=AssertionError("禁止实际联网或启动模型"))
            obj.start()
            self.addCleanup(obj.stop)

    def test_placeholders_are_not_recommendations(self):
        from optiscout.plan import plan
        cards = self.script["judge"]["_by_id"]
        cards["C02"].update(cost=" 待确认。", expected_gain="待验证")
        cards["C01"].update(problem="待确认")
        result = run_pipeline(self.options, self.cfg)
        self.assertTrue(result["ok"], result.get("error"))
        report = result["report"]
        self.assertEqual([c["id"] for c in report["top3"]], ["G01"])
        self.assertEqual(report["adopt_libraries"], [])
        self.assertEqual(report["counts"]["unverified"], 2)
        self.assertEqual(report["counts"]["replace_with_library"], 0)
        self.assertEqual(report["counts"]["write_ourselves"], 0)
        with self.assertRaisesRegex(ValueError, "未核实"):
            plan(self.folder, only="C02", cfg=self.cfg)

    def test_old_placeholder_card_is_filtered_from_panel_and_plan(self):
        from optiscout.common import save
        from optiscout.plan import plan
        from optiscout.webui import run_view
        self.assertTrue(run_pipeline(self.options, self.cfg)["ok"])
        for filename, lists in (("references.json", ("cards",)), ("report.json", ("items", "top3"))):
            data = read(self.folder / filename)
            for key in lists:
                next(c for c in data[key] if c["id"] == "C02")["cost"] = "TBD"
            save(self.folder / filename, **data)
        panel = run_view(self.cfg, self.folder)
        self.assertNotIn("C02", [r["id"] for r in panel["report"]["top3"]])
        self.assertEqual(plan(self.folder, cfg=self.cfg)["candidate_id"], "C01")
        with self.assertRaisesRegex(ValueError, "尚未核实"):
            plan(self.folder, only="C02", cfg=self.cfg)

    def test_three_full_plus_gap(self):
        events = []
        self.options.on_event = events.append
        self.options.max_candidates = 3
        result = run_pipeline(self.options, self.cfg)
        self.assertTrue(result["ok"], result.get("error"))
        report = result["report"]
        self.assertEqual(report["count"], 4)
        self.assertEqual(report["counts"], dict(total=4, verified=4, unverified=0, replace_with_library=1,
                                                write_ourselves=1, adapt_implementation=1, no_action=1))
        self.assertEqual([row["id"] for row in report["top3"]], ["C02", "C01", "G01"])
        for key in ("simulated", "summary", "counts", "profile", "top3", "adopt_libraries", "items", "competitors",
                    "unverified", "rejected", "markdown", "count", "schema_version"):
            self.assertIn(key, report)
        for c in report["items"]:
            fields = """rank id category category_label title verdict verdict_label status impact effort risk
            locations evidence evidence_redacted_type verify problem expected_gain cost reason issues stable_key
            refs has_gpl_warning next_cmd"""
            self.assertTrue(set(fields.split()) <= c.keys())
            self.assertTrue(all(c[k] and c[k] != "待确认" for k in ("problem", "expected_gain", "cost")))
            self.assertEqual(c["next_cmd"], f'optiscout plan "{self.folder}" --only {c["id"]}')
            for r in c["refs"]:
                self.assertTrue(r["link_safe"])
                self.assertIn(r["license_level"], ("ok", "warn", "danger", "unknown"))
                self.assertIn(r["maintenance_level"], ("ok", "warn", "danger", "unknown"))
        self.assertTrue(report["simulated"])
        self.assertNotIn("None", report["markdown"])
        self.assertEqual((self.folder / "report.md").read_text("utf8"), report["markdown"])
        self.assertEqual(report, read(self.folder / "report.json"))
        self.assertFalse((self.folder / "profile.md").exists())
        queries = read(self.folder / "queries.json")["queries"]
        self.assertNotIn("npm", {q["provider"] for q in queries})
        calls = [e["data"]["role"] for e in events if e["event"] == "model_start"]
        self.assertEqual(calls, ["analyst", "scout", "compare", "scout", "judge"])
        self.assertEqual(events, read_events(self.folder))
        self.assertEqual([e["seq"] for e in events], list(range(1, len(events)+1)))
        self.assertEqual(read_events(self.folder, 3), events[3:])
        self.assertEqual(len([e for e in events if e["event"] == "candidate_progress"]), 4)
        state = load_run_state(self.folder)
        self.assertEqual(state["state"]["status"], "done")
        self.assertEqual(state["state"]["current_stage"], "report")
        self.assertEqual(state["state"]["progress"]["stage_index"], 3)
        self.assertEqual(state["report"], report)
        self.assertEqual(list_runs(self.cfg), list_runs(self.folder.parent))
        self.assertEqual(list_runs(self.cfg)[0]["counts"], report["counts"])
        self.assertEqual(list_runs(self.cfg)[0]["project_key"], report["profile"]["project_key"])

    def test_project_and_run_aliases_use_the_same_canonical_paths(self):
        from optiscout.plan import plan
        # 保留系统 TEMP 的原始写法，覆盖 Windows runner 使用短目录名的情况。
        alias = Path(tempfile.gettempdir()) / self.work.name / "project" / ".."
        self.options.target = str(alias / "project")
        self.options.run_dir = str(alias / "records" / "one")
        result = run_pipeline(self.options, self.cfg)
        self.assertTrue(result["ok"], result.get("error"))
        self.assertEqual(result["run_dir"], str(self.folder))
        self.assertEqual(read(self.folder / "state.json")["target"], str(self.target))
        self.assertEqual(result["report"]["top3"][0]["next_cmd"], f'optiscout plan "{self.folder}" --only C02')
        self.assertEqual(plan(self.options.run_dir, only="C02", cfg=self.cfg)["candidate_id"], "C02")

    def test_no_writes_and_partial_events(self):
        self.assertEqual(list_runs(self.cfg), [])
        self.assertIsNone(load_run_state(self.folder)["state"])
        self.assertEqual(read_events(self.folder), [])
        self.assertFalse(self.folder.parent.exists())
        self.folder.mkdir(parents=True)
        (self.folder / "events.jsonl").write_bytes(b'{"seq":1}\nnot json\n{"seq":2')
        (self.folder / "state.json").write_text("{", "utf8")
        self.assertEqual(read_events(self.folder), [{"seq": 1}])
        self.assertIsNone(load_run_state(self.folder)["state"])

    def test_reverse_event_blocks_match_complete_lines(self):
        for data in (b"", b"\n", b"a", b"abc\n\n", b"abc\r\ndef\npartial", b"\n\nlast\n",
                     "一行\n🐍\n跨块写入的中文\n还没有结束".encode()):
            for width in range(1, len(data) + 3):
                with self.subTest(width=width, data=data):
                    self.assertEqual(list(_reverse_lines(io.BytesIO(data), width)),
                                     list(reversed(data.split(b"\n")[:-1])))

    def test_recent_events_match_full_stream_despite_corruption(self):
        self.folder.mkdir(parents=True)
        rows = [json.dumps(dict(seq=i, message="中" * (50000 if i == 125 else i)),
                           ensure_ascii=False).encode() for i in range(1, 153)]
        invalid = [b'{"seq":true}', b'{"seq":0}', b'{', b'\xff', b'[]', b'['*1500+b']'*1500]
        path = self.folder / "events.jsonl"
        path.write_bytes(b"\r\n".join(rows[:130] + invalid + rows[130:]) + b'\n{"seq":153}')
        self.assertEqual(load_run_state(self.folder)["events"], read_events(self.folder)[-100:])
        self.assertEqual([r["seq"] for r in recent_events(self.folder)], list(range(53, 153)))
        self.assertEqual([r["seq"] for r in read_events(self.folder, 150)], [151, 152])
        self.assertEqual(recent_events(self.folder, 0), [])
        with path.open("ab") as stream:
            stream.write(b"\n")
        self.assertEqual(recent_events(self.folder, 1), [{"seq": 153}])

    def test_recent_events_read_only_tail_and_skip_unfinished_record(self):
        class Counted(io.BytesIO):
            read_bytes = 0

            def read(self, n=-1):
                raw = super().read(n)
                self.read_bytes += len(raw)
                return raw

        rows = b"".join(b'{"seq":%d}\n' % n for n in range(1, 50001))
        stream = Counted(rows + b"unfinished" * 16000)
        with patch.object(Path, "open", return_value=stream):
            self.assertEqual(recent_events(self.folder), [{"seq": n} for n in range(49901, 50001)])
        self.assertLessEqual(stream.read_bytes, 3 * 65536)
        self.assertFalse(self.folder.exists())

    def test_tamper_even_on_backend_failure(self):
        self.options.command = "scan"
        pipe = Pipeline(self.options, self.cfg)
        def change(message, **kwargs):
            self.assertEqual(kwargs["cwd"], self.target)
            (self.target / "main.py").write_text("现场", "utf8")
            (self.target / ".env").write_text("local-only", "utf8")
            return Result(False, error="ordinary error")
        with patch.object(pipe.models["fake"], "call", side_effect=change):
            with self.assertRaisesRegex(RuntimeError, "已保留现场，未自动回滚"):
                pipe.execute()
        self.assertEqual((self.target / "main.py").read_text("utf8"), "现场")
        self.assertEqual((self.target / ".env").read_text("utf8"), "local-only")
        state = read(self.folder / "state.json")
        self.assertEqual(state["status"], "failed")
        self.assertEqual(state["tamper_warning"]["changed"], [".env", "main.py"])
        self.assertEqual(state["tamper_warning"]["role"], "analyst")
        self.assertFalse(list((self.folder / "calls").glob("*.answer.json")))
        self.assertIn("tamper_detected", [e["event"] for e in read_events(self.folder)])
        for name in ("log.txt", "state.json", "events.jsonl"):
            self.assertNotIn("local-only", (self.folder / name).read_text("utf8"))

    def test_tamper_on_success_or_exception(self):
        for role in ("scout", "judge", "compare", "web"):
            pipe = Pipeline(self.options, self.cfg)
            def modify(*args, **kwargs):
                (self.target / (role + ".txt")).write_text("retained", "utf8")
                if role == "compare":
                    raise OSError("backend failed")
                return Result(True, data={"ok": True})
            with patch.object(pipe.models["fake"], "call", side_effect=modify):
                with self.assertRaisesRegex(RuntimeError, "已保留现场"):
                    pipe.model(role, {})
            self.assertEqual(pipe.state["tamper_warning"]["added"], [role + ".txt"])
            self.assertFalse(list((self.folder / "calls").glob("*.answer.json")))

    def test_web_isolation(self):
        self.cfg["roles"]["scout"] = "claude"
        self.options.offline = False
        pipe = Pipeline(self.options, self.cfg)
        calls = []
        def launch(prompt, file, cwd, role, mode, timeout):
            self.assertEqual(file.parent, cwd)
            self.assertFalse(cwd.is_relative_to(self.folder))
            self.assertFalse(cwd.is_relative_to(self.target))
            self.assertEqual(list(cwd.iterdir()), [file])
            self.assertEqual(timeout, 180)
            calls.append(cwd)
            return ProcResult(0, '{"result":"{}"}', "password=mock-value", False, 0)
        with patch.object(pipe.models["claude"], "_launch", side_effect=launch):
            pipe.model("web", {"query": "python"})
        files = list((self.folder / "calls").iterdir())
        self.assertEqual(len(files), 1)
        self.assertTrue(files[0].name.endswith(".raw.json"))
        self.assertNotIn("mock-value", files[0].read_text("utf8"))
        self.assertFalse(calls[0].exists())

    def test_guarded_repair(self):
        self.cfg["roles"]["analyst"] = "claude"
        self.options.offline = False
        pipe = Pipeline(self.options, self.cfg)
        calls = []
        def launch(prompt, file, cwd, role, mode, timeout):
            calls.append(cwd)
            if len(calls) == 2:
                (self.target / "edit").write_text("changed", "utf8")
            return ProcResult(0, '{"result":"bad"}' if len(calls) == 1 else '{"result":"{}"}', "", False, 0)
        with patch.object(pipe.models["claude"], "_launch", side_effect=launch):
            with self.assertRaisesRegex(RuntimeError, "已保留现场"):
                pipe.model("analyst", {})
        self.assertEqual(calls, [self.target, self.target])
        self.assertFalse(list((self.folder / "calls").glob("*.answer.json")))

    def test_resume_cross_command(self):
        self.options.baseline = True
        self.options.test = "not-executed"
        self.options.offline = False
        pipe = Pipeline(self.options, self.cfg)
        original = pipe.models["fake"].call
        def crash(message, **kwargs):
            if kwargs["role"] == "judge":
                raise RuntimeError("中断")
            return original(message, **kwargs)
        with patch("optiscout.pipeline.baseline", return_value=[]), \
                patch.object(pipe.models["fake"], "call", side_effect=crash):
            with self.assertRaisesRegex(RuntimeError, "中断"):
                pipe.execute()
        resumed = Pipeline(RunOptions(command="scout", target=str(self.folder)), self.cfg)
        with patch.object(resumed.models["fake"], "call", wraps=resumed.models["fake"].call) as backend:
            resumed.execute()
        self.assertTrue(resumed.retry_stage)
        self.assertEqual([c.kwargs["role"] for c in backend.call_args_list], ["judge"])

    def test_preview(self):
        self.options.command = "scan"
        Pipeline(self.options, self.cfg).execute()
        opts = RunOptions(command="scout", target=str(self.folder), dry_run=True)
        result = run_pipeline(opts, self.cfg)
        self.assertTrue(result["ok"])
        self.assertEqual(read(self.folder / "preview/state.json")["preview_of"], str(self.folder))

    def test_batch_missing_ids(self):
        self.script["scout"]["_by_id"].pop("C02")
        self.script["judge"]["_by_id"].pop("C03")
        self.script["compare"]["feature_gaps"][0]["id"] = "../../evil\n# H1"
        self.script["analyst"]["candidates"][0]["id"] = ".."
        result = run_pipeline(self.options, self.cfg)
        self.assertTrue(result["ok"], result.get("error"))
        rows = result["report"]["items"]
        self.assertTrue(all(ID_RE.fullmatch(c["id"]) for c in rows))
        self.assertEqual(next(c for c in rows if c["id"] == "C03")["status"], "unverified")
        self.assertEqual(next(c for c in rows if c["id"] == "C02")["status"], "verified")
        self.assertTrue(any(q["query"] == "python deduplication" for q in read(self.folder / "queries.json")["queries"]))

    def test_json_cli(self):
        for command in ("run", "scan", "probe", "plan", "improve", "doctor"):
            argv = ["--json", command, "--config", str(FIX / "fake.json"), "--offline",
                    "--run-dir", str(self.folder.parent / command)]
            if command in ("scan", "run"):
                argv += [str(self.target)]
            elif command == "probe":
                argv += ["npm", "python"]
            with patch("optiscout.cli.doctor", return_value={"test": "☀"}), \
                    contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(main(argv), 0)
            obj = json.loads(out.getvalue())
            self.assertTrue(obj["ok"])
            self.assertEqual(obj["command"], command)
        for command in ("scout", "report"):
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(main([command, str(self.folder.parent / "scan"), "--json", "--offline",
                                       "--config", str(FIX / "fake.json")]), 0)
            self.assertEqual(json.loads(out.getvalue())["command"], command)

    def test_json_cli_errors_and_gbk(self):
        self.put("bad.json", '{"key": }')
        for name in ("bad.json", "missing.json"):
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertNotEqual(main(["doctor", "--config", str(self.work / name), "--json"]), 0)
            obj = json.loads(out.getvalue())
            self.assertFalse(obj["ok"])
            self.assertIn(name, obj["error"]["message"])
            if name == "bad.json":
                self.assertIn("列", obj["error"]["message"])
        buf = io.BytesIO()
        stream = io.TextIOWrapper(buf, encoding="gbk")
        with patch("optiscout.cli.doctor", return_value={"test": "🚀"}), contextlib.redirect_stdout(stream):
            main(["doctor", "--json", "--config", str(FIX / "fake.json")])
        stream.flush()
        self.assertIn("🚀", buf.getvalue().decode("utf8"))
        stream.detach()

    def test_budget_event_and_partial_resume(self):
        with patch("optiscout.pipeline.scout", side_effect=BudgetExceeded("未查完")):
            result = run_pipeline(self.options, self.cfg)
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "partial")
        state = load_run_state(self.folder)
        self.assertIn("未查完", state["state"]["error"]["message"])
        events = [row["event"] for row in state["events"]]
        self.assertIn("budget_exceeded", events)
        self.assertEqual(events[-1], "run_partial")
        self.assertFalse((self.folder / "report.json").exists())
        with patch("optiscout.pipeline.profile", side_effect=AssertionError):
            self.assertTrue(run_pipeline(self.options, self.cfg)["ok"])

    def test_probe_api(self):
        opts = RunOptions.for_probe("npm", "lru cache", target=str(self.target), run_dir=str(self.folder), offline=True)
        result = run_pipeline(opts, self.cfg)
        self.assertTrue(result["ok"], result.get("error"))
        self.assertEqual(result["query_status"], "模拟")
        self.assertEqual(list_runs(self.cfg)[0]["kind"], "probe")

    def test_batch_limit_and_malformed_sibling(self):
        self.cfg["judge_batch_size"] = 2
        self.script["judge"]["_by_id"]["C02"]["refs"] = "bad"
        result = run_pipeline(self.options, self.cfg)
        self.assertTrue(result["ok"], result.get("error"))
        events = read_events(self.folder)
        self.assertEqual(sum(e["event"] == "model_start" and e["data"].get("role") == "judge"
                             for e in events), 2)
        self.assertEqual(result["report"]["counts"]["unverified"], 1)
        self.assertEqual(result["report"]["counts"]["verified"], 3)

    def test_public_files(self):
        defaults = read(ROOT / "config.default.json")
        self.assertEqual(defaults["backends"]["codex_script"]["via"], "direct")
        paths = [ROOT / name for name in ("config.default.json", "README.md", "optiscout.py", "optiscout.cmd")]
        for folder in ("docs", "tests", "prompts", "optiscout"):
            paths.extend(p for p in (ROOT / folder).rglob("*") if p.is_file() and "__pycache__" not in p.parts)
        for path in paths:
            data = path.read_text("utf8").lower()
            for private in (str(Path.home()), str(ROOT), "cock" + "pit"):
                self.assertNotIn(private.lower(), data, path.name)
