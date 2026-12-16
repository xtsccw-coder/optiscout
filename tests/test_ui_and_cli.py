import contextlib
import http.client
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from unittest.mock import patch

from optiscout.autoconfig import build_local_config, ensure_local_config
from optiscout.cli import error_info, main, normalize_argv
from optiscout.common import ROOT, merge, read, save, validate_config
from optiscout.pipeline import BudgetExceeded, RunOptions, run_pipeline
from optiscout.records import build_resume_cmd, extract_resume_options, list_runs
from optiscout.report import build_report_data, link as md_link
from optiscout.webui import APP_ID, PanelServer, _after_window, _normalize_ref, _resolve_initial_run, panel_url, ping
from test_core import FIX, LocalCase


class CmdLauncherTests(LocalCase):
    def test_cmd_files_are_strict_crlf_and_gitattributes_set(self):
        attrs = (ROOT / ".gitattributes").read_text("utf-8")
        self.assertIn("*.cmd text eol=crlf", attrs)
        for name in ("optiscout.cmd", "optiscout-drop.cmd"):
            raw = (ROOT / name).read_bytes()
            self.assertGreater(raw.count(b"\r\n"), 0, name)
            self.assertEqual(raw.replace(b"\r\n", b"").count(b"\n"), 0, f"{name} 不得含裸 LF")
            self.assertIn(b"DisableDelayedExpansion", raw, name)
            self.assertIn(b"-B", raw, name)

    def test_real_windows_cmd_passthrough_exit_code_and_special_path(self):
        if os.name != "nt":
            self.skipTest("仅 Windows")
        weird_proj = self.work / "proj & (test) ! '1'"
        shutil.copytree(FIX / "sample_project", weird_proj)
        records = self.work / "records"
        run_dir = records / "weird_run"
        cfg_path = self.work / "fake cfg.json"
        cfg_patch = read(FIX / "fake.json")
        cfg_patch.pop("schema_version", None)
        cfg_patch["record_root"] = str(records)
        save(cfg_path, **cfg_patch)

        # 绝对路径调用 optiscout.cmd + 含特殊字符目录 + --offline --config --json：零 pause、完整透传、退出码 0
        cmd_exe = str(ROOT / "optiscout.cmd")
        proc = subprocess.run(
            ["cmd.exe", "/d", "/c", cmd_exe, str(weird_proj), "--run-dir", str(run_dir),
             "--offline", "--config", str(cfg_path), "--json"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["command"], "run")

        # 失败调用必须真实透传非零退出码（不吞成 0）
        proc_fail = subprocess.run(
            ["cmd.exe", "/d", "/c", cmd_exe, "./no_such_dir_cmd_test", "--json"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        self.assertEqual(proc_fail.returncode, 1)
        self.assertFalse(json.loads(proc_fail.stdout)["ok"])

        # 隔离 python 时返回 9009 且绝不挂在 pause
        env_no_py = dict(os.environ, PATH=str(self.work))
        proc_9009 = subprocess.run(
            ["cmd.exe", "/d", "/c", cmd_exe, str(weird_proj)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            env=env_no_py,
            timeout=15,
        )
        self.assertEqual(proc_9009.returncode, 9009)

        # 独立拖拽脚本在 OPTISCOUT_NO_PAUSE=1 下同样真实透传非零退出码
        env_drop = dict(os.environ, OPTISCOUT_NO_PAUSE="1")
        proc_drop = subprocess.run(
            ["cmd.exe", "/d", "/c", str(ROOT / "optiscout-drop.cmd"), "./no_such_drop_dir"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            env=env_drop,
            timeout=15,
        )
        self.assertEqual(proc_drop.returncode, 1)


class CliUsabilityTests(LocalCase):
    def setUp(self):
        super().setUp()
        self.target = self.work / "project"
        shutil.copytree(FIX / "sample_project", self.target)
        self.records = self.work / "records"
        self.cfg_path = self.work / "fake_local.json"
        cfg_patch = read(FIX / "fake.json")
        cfg_patch.pop("schema_version", None)
        cfg_patch["record_root"] = str(self.records)
        save(self.cfg_path, **cfg_patch)
        for name in ("optiscout.search.get_json", "optiscout.search.run_process",
                     "optiscout.backends.run_process", "optiscout.backends.magpie"):
            obj = patch(name, side_effect=AssertionError("禁止实际联网或启动模型"))
            obj.start()
            self.addCleanup(obj.stop)

    def test_empty_argv_quickstart_and_empty_string_rejected(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = main([])
        self.assertEqual(rc, 0)
        self.assertIn("optiscout <项目目录>", out.getvalue())

        # M10: 空字符串参数绝不误扫当前目录
        with self.assertRaisesRegex(ValueError, "目标目录不能为空"):
            normalize_argv(["", "--offline"])
        with contextlib.redirect_stdout(io.StringIO()) as out2:
            rc2 = main(["", "--offline", "--json"])
        self.assertEqual(rc2, 1)
        self.assertIn("不能为空", json.loads(out2.getvalue())["error"]["message"])

        # L1: 相对路径与未知标识符均有明确提示
        with self.assertRaisesRegex(ValueError, "目标目录不存在"):
            normalize_argv(["./missing_dir_xyz"])
        with self.assertRaisesRegex(ValueError, "未知命令或不存在的目录"):
            normalize_argv(["missing_dir_xyz"])

    def test_direct_dir_run_and_safe_resume_preserves_offline_and_config(self):
        run_dir = self.records / "budget_run"
        with patch("optiscout.pipeline.scout", side_effect=BudgetExceeded("已达预算上限")), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            rc = main([str(self.target), "--run-dir", str(run_dir), "--offline",
                       "--config", str(self.cfg_path), "--max-candidates", "2", "--json"])
        self.assertEqual(rc, 1)
        obj = json.loads(out.getvalue())
        self.assertEqual(obj["status"], "partial")
        rcmd = obj["error"]["resume_cmd"]
        # S3: 续跑命令必须保留 --offline / --config / --max-candidates
        self.assertIn("--offline", rcmd)
        self.assertIn("--config", rcmd)
        self.assertIn("--max-candidates 2", rcmd)

        # 直接传运行目录续跑时，normalize_argv 自动带回原有离线参数和配置，绝不升级为真实模型
        norm = normalize_argv([str(run_dir)])
        self.assertIn("--offline", norm)
        self.assertIn("--config", norm)
        self.assertIn("--max-candidates", norm)
        self.assertIn("2", norm)

        # 实际用不带 --offline 的直接目录调用续跑，确保完全离线完成且产出结论先行报告
        with contextlib.redirect_stdout(io.StringIO()) as out2, contextlib.redirect_stderr(io.StringIO()):
            rc2 = main([str(run_dir)])
        self.assertEqual(rc2, 0)
        self.assertIn("=== 一句话结论 ===", out2.getvalue())
        md_text = (run_dir / "report.md").read_text("utf-8")
        self.assertIn("## 一句话结论", md_text)
        self.assertIn("## 最值得做的 3 件事（Top 3）", md_text)
        self.assertIn("【别自己写了，用现成库】", md_text)
        self.assertIn("<details>", md_text)
        self.assertLess(md_text.index("C02"), md_text.index("C01"))

    def test_probe_default_creates_no_empty_record_dir(self):
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            rc = main(["probe", "npm", "python", "--offline", "--json", "--config", str(self.cfg_path)])
        self.assertEqual(rc, 0)
        payload = json.loads(out.getvalue())
        self.assertTrue(payload["ok"])
        self.assertIsNone(payload["run_dir"])
        self.assertFalse(self.records.exists())

    def test_json_single_object_for_web_help_and_keyboard_interrupt(self):
        # M3 + N9: --json --help 与子命令 web --help --json 均返回精准单对象 JSON
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(["--json", "--help"]), 0)
        help_obj = json.loads(out.getvalue())
        self.assertTrue(help_obj["ok"])
        self.assertIn("optiscout", help_obj["data"]["help"])

        with contextlib.redirect_stdout(io.StringIO()) as out_wh:
            self.assertEqual(main(["web", "--help", "--json"]), 0)
        wh_obj = json.loads(out_wh.getvalue())
        self.assertTrue(wh_obj["ok"])
        self.assertIn("--port", wh_obj["data"]["help"])
        self.assertIn("--no-open", wh_obj["data"]["help"])

        # N8: scout/report/run 空字符串目标统一在自动初始化前报 ValueError，绝不抛 AttributeError
        empty_root = self.work / "n8_root"
        empty_root.mkdir()
        with patch("optiscout.cli.ROOT", empty_root), patch("optiscout.cli.ensure_local_config", side_effect=AssertionError("不应触发自动初始化")):
            for bad_argv in (["scout", "", "--json"], ["report", "", "--json"], ["run", "", "--json"]):
                with contextlib.redirect_stdout(io.StringIO()) as out_e:
                    self.assertEqual(main(bad_argv), 1)
                eobj = json.loads(out_e.getvalue())
                self.assertEqual(eobj["error"]["type"], "ValueError")
                self.assertIn("不能为空", eobj["error"]["message"])

        # N1: 显式跨命令续跑（run --run-dir、scout <dir>、scan --run-dir）必须全部继承原离线/配置/候选上限，绝不升级真模型
        n1_dir = self.records / "n1_cross_cmd_resume"
        with patch("optiscout.pipeline.scout", side_effect=BudgetExceeded("预算到达")), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["run", str(self.target), "--run-dir", str(n1_dir), "--offline",
                                   "--config", str(self.cfg_path), "--max-candidates", "2", "--json"]), 1)
        # 在默认目录无 config.local.json 且禁止 auto_init 与真实后端下，逐一验证三种显式续跑均完全离线通过
        n1_root = self.work / "n1_empty_root"
        n1_root.mkdir()
        with patch("optiscout.cli.ROOT", n1_root), \
                patch("optiscout.cli.ensure_local_config", side_effect=AssertionError("离线续跑不应触发自动初始化")):
            with contextlib.redirect_stdout(io.StringIO()) as out_s:
                self.assertEqual(main(["scout", str(n1_dir), "--json"]), 0)
            self.assertTrue(json.loads(out_s.getvalue())["ok"])
            with contextlib.redirect_stdout(io.StringIO()) as out_r:
                self.assertEqual(main(["run", str(self.target), "--run-dir", str(n1_dir), "--json"]), 0)
            r_obj = json.loads(out_r.getvalue())
            self.assertTrue(r_obj["ok"])
            self.assertTrue(r_obj["data"]["report"]["simulated"])
            with contextlib.redirect_stdout(io.StringIO()) as out_sc:
                self.assertEqual(main(["scan", str(self.target), "--run-dir", str(n1_dir), "--json"]), 0)
            self.assertTrue(json.loads(out_sc.getvalue())["ok"])
        # 历史缺失 run_options 且无明确 simulated=False 的 state 默认保守维持 offline=True
        self.assertTrue(extract_resume_options({"target": str(self.target), "stages": {}})["offline"])

        for argv in (["--json", "web"], ["web", "--json"]):
            with contextlib.redirect_stdout(io.StringIO()) as out_w:
                self.assertEqual(main(argv), 1)
            wobj = json.loads(out_w.getvalue())
            self.assertFalse(wobj["ok"])
            self.assertEqual(wobj["command"], "web")

        # KeyboardInterrupt 返回 130 且 status=partial
        run_dir = self.records / "kb_run"
        with patch("optiscout.pipeline.scout", side_effect=KeyboardInterrupt()), \
                contextlib.redirect_stdout(io.StringIO()) as out_kb:
            rc_kb = main(["run", str(self.target), "--run-dir", str(run_dir),
                          "--offline", "--json", "--config", str(self.cfg_path)])
        self.assertEqual(rc_kb, 130)
        kb_obj = json.loads(out_kb.getvalue())
        self.assertEqual(kb_obj["status"], "partial")
        self.assertIn("--offline", kb_obj["error"]["resume_cmd"])

        # preview/ 明确提示
        run_dir2 = self.records / "preview_src"
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["scan", str(self.target), "--run-dir", str(run_dir2), "--offline", "--json", "--config", str(self.cfg_path)]), 0)
            self.assertEqual(main(["scout", str(run_dir2), "--dry-run", "--offline", "--json", "--config", str(self.cfg_path)]), 0)
        with contextlib.redirect_stdout(io.StringIO()) as out3:
            self.assertEqual(main(["report", str(run_dir2 / "preview"), "--offline", "--json", "--config", str(self.cfg_path)]), 1)
        self.assertIn("preview/", json.loads(out3.getvalue())["error"]["message"])

        # 篡改报警不提供续跑命令
        tamper = error_info(RuntimeError("analyst 只读调用期间目标发生变动，已保留现场，未自动回滚"),
                            run_dir=str(run_dir), target=str(self.target), command="run")
        self.assertNotIn("resume_cmd", tamper)

    def test_pythonw_launcher_logs_nonzero_exit(self):
        # M2: pythonw 无控制台（stdout/stderr=None）遇到非零退出码必写脱敏错误日志
        spec = importlib.util.spec_from_file_location("optiscout_ui_mod", str(ROOT / "optiscout_ui.pyw"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        fake_home = self.work / "fake_home"
        fake_home.mkdir()
        with patch.object(mod.Path, "home", return_value=fake_home), \
                patch.object(sys, "stdout", None), patch.object(sys, "stderr", None):
            rc = mod.launch(["--config", str(self.work / "not_exist_cfg.json")])
        self.assertNotEqual(rc, 0)
        log_file = fake_home / ".optiscout" / "panel-error.log"
        self.assertTrue(log_file.is_file())
        self.assertIn("not_exist_cfg.json", log_file.read_text("utf-8"))

        # N5: 脱敏模块不可用时绝不写入原始错误正文
        secret_token = "RAW_SENSITIVE_BODY_XYZ987"
        with patch.object(mod.Path, "home", return_value=fake_home), \
                patch.dict(sys.modules, {"optiscout.privacy": None}):
            mod._write_error_log(secret_token, exc_type="RuntimeError", code=2)
        content = log_file.read_text("utf-8")
        self.assertNotIn(secret_token, content)
        self.assertIn("脱敏模块不可用", content)


class AutoConfigTests(LocalCase):
    def setUp(self):
        super().setUp()
        for name in ("optiscout.search.get_json", "optiscout.search.run_process",
                     "optiscout.backends.run_process", "optiscout.backends.magpie"):
            obj = patch(name, side_effect=AssertionError("禁止实际联网或启动模型"))
            obj.start()
            self.addCleanup(obj.stop)

    def test_dual_single_claude_magpie_excluded_and_concurrent_race(self):
        fake_codex = str(self.put("codex.exe", "stub"))
        fake_agy = str(self.put("agy.exe", "stub"))
        fake_claude = str(self.put("claude.exe", "stub"))
        target = self.work / "config.local.json"

        # 1) 双后端（codex_exec + antigravity）生成合法配置，L3: existed_before=False
        with patch("optiscout.autoconfig.find_codex", return_value=fake_codex), \
                patch("optiscout.autoconfig.find_agy", return_value=fake_agy), \
                patch("optiscout.autoconfig.google_signed", return_value=True), \
                patch("optiscout.autoconfig.find_claude", return_value=fake_claude), \
                patch("optiscout.autoconfig.listening", return_value=True), \
                patch("optiscout.autoconfig.find_gh", return_value="gh"):
            info = ensure_local_config(target)
        self.assertTrue(info["created"])
        self.assertFalse(info["existed_before"])
        written = read(target)
        self.assertEqual(written["roles"]["analyst"], "codex_exec")
        self.assertEqual(written["roles"]["judge"], "antigravity")
        self.assertNotIn("claude", written["backends"])
        self.assertNotIn("magpie", written["backends"])
        validate_config(merge(read(ROOT / "config.default.json"), written))

        # 2) M5: 仅探测到 claude + magpie 时，绝不自动选用！
        only_cm = {
            "codex_exec": {"available": False, "auto_selectable": True, "exe": "", "info": ""},
            "antigravity": {"available": False, "auto_selectable": True, "exe": "", "signed": False, "stamp_file": "", "info": ""},
            "claude": {"available": True, "auto_selectable": False, "exe": fake_claude, "info": "found"},
            "magpie": {"available": True, "auto_selectable": False, "base_url": "http://127.0.0.1:3425", "info": "found"},
            "gh": {"available": False, "auto_selectable": False, "exe": "", "info": ""},
        }
        patch_cm, meta_cm = build_local_config(only_cm)
        self.assertIsNone(patch_cm)
        self.assertEqual(meta_cm["available"], [])
        self.assertEqual(meta_cm["detected_only"], ["claude", "magpie"])

        # 3) S5: 并发竞态——探测期间另一进程抢先创建了目标文件，非 --force 绝不覆盖！
        race_target = self.work / "race.local.json"
        def detect_and_race(**kwargs):
            save(race_target, roles={"analyst": "fake"})
            return {
                "codex_exec": {"available": True, "auto_selectable": True, "exe": fake_codex, "info": "ok"},
                "antigravity": {"available": False, "auto_selectable": True, "exe": "", "signed": False, "stamp_file": "", "info": ""},
                "claude": {"available": False, "auto_selectable": False, "exe": "", "info": ""},
                "magpie": {"available": False, "auto_selectable": False, "base_url": "", "info": ""},
                "gh": {"available": False, "auto_selectable": False, "exe": "", "info": ""},
            }
        with patch("optiscout.autoconfig.detect_environment", side_effect=detect_and_race):
            r_info = ensure_local_config(race_target, force=False)
        self.assertFalse(r_info["created"])
        self.assertTrue(r_info["existed_before"])
        self.assertEqual(read(race_target)["roles"]["analyst"], "fake")

        # 4) S5: CLI `--config <custom> init --force` 写向 custom，绝不碰默认 config.local.json
        custom = self.work / "custom_init.json"
        with patch("optiscout.autoconfig.find_codex", return_value=fake_codex), \
                patch("optiscout.autoconfig.find_agy", return_value=""), \
                patch("optiscout.autoconfig.find_claude", return_value=""), \
                patch("optiscout.autoconfig.listening", return_value=False), \
                patch("optiscout.autoconfig.find_gh", return_value=""), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            rc = main(["--config", str(custom), "init", "--force", "--json"])
        self.assertEqual(rc, 0)
        self.assertTrue(custom.is_file())
        self.assertEqual(Path(json.loads(out.getvalue())["data"]["path"]).resolve(), custom.resolve())

        # 5) M5: 0 自动可用后端时，首次运行直接报错退出，不创建运行目录
        proj = self.work / "p_zero"
        shutil.copytree(FIX / "sample_project", proj)
        rec_zero = self.work / "zero_records"
        empty_root = self.work / "empty_root"
        empty_root.mkdir()
        with patch("optiscout.cli.ROOT", empty_root), \
                patch("optiscout.autoconfig.ROOT", empty_root), \
                patch("optiscout.autoconfig.find_codex", return_value=""), \
                patch("optiscout.autoconfig.find_agy", return_value=""), \
                patch("optiscout.autoconfig.find_claude", return_value=fake_claude), \
                patch("optiscout.autoconfig.listening", return_value=True), \
                patch("optiscout.autoconfig.find_gh", return_value=""), \
                contextlib.redirect_stdout(io.StringIO()) as out_z:
            rc_z = main(["run", str(proj), "--run-dir", str(rec_zero / "r1"), "--json"])
        self.assertEqual(rc_z, 1)
        self.assertFalse(rec_zero.exists())
        self.assertFalse((empty_root / "config.local.json").exists())
        self.assertIn("未探测到允许自动选用", json.loads(out_z.getvalue())["error"]["message"])

        # 6) N6: 短写/异常时清理半成品文件；已有有效配置执行 init --force 但 0 可自动选用后端时返非零且保留原配置
        short_target = self.work / "short_write.json"
        writes = [3, 0]
        def fake_write(fd, data):
            return writes.pop(0) if writes else 0
        with patch("optiscout.autoconfig.find_codex", return_value=fake_codex), \
                patch("optiscout.autoconfig.find_agy", return_value=""), \
                patch("optiscout.autoconfig.find_claude", return_value=""), \
                patch("optiscout.autoconfig.listening", return_value=False), \
                patch("optiscout.autoconfig.find_gh", return_value=""), \
                patch("optiscout.autoconfig.os.write", side_effect=fake_write):
            with self.assertRaises(OSError):
                ensure_local_config(short_target, force=False)
        self.assertFalse(short_target.exists())

        keep_cfg = self.work / "keep_existing.json"
        save(keep_cfg, roles={"analyst": "fake"})
        with patch("optiscout.autoconfig.find_codex", return_value=""), \
                patch("optiscout.autoconfig.find_agy", return_value=""), \
                patch("optiscout.autoconfig.find_claude", return_value=fake_claude), \
                patch("optiscout.autoconfig.listening", return_value=False), \
                patch("optiscout.autoconfig.find_gh", return_value=""), \
                contextlib.redirect_stdout(io.StringIO()) as out_f:
            rc_f = main(["--config", str(keep_cfg), "init", "--force", "--json"])
        self.assertEqual(rc_f, 1)
        f_obj = json.loads(out_f.getvalue())
        self.assertFalse(f_obj["ok"])
        self.assertEqual(read(keep_cfg)["roles"]["analyst"], "fake")


class WebUiTests(LocalCase):
    def setUp(self):
        super().setUp()
        self.target = self.work / "project"
        shutil.copytree(FIX / "sample_project", self.target)
        self.records = self.work / "records"
        self.cfg["record_root"] = str(self.records)
        self.run_dir = self.records / "2026-12-17_031000_sample_project"
        for name in ("optiscout.search.get_json", "optiscout.search.run_process",
                     "optiscout.backends.run_process", "optiscout.backends.magpie"):
            obj = patch(name, side_effect=AssertionError("禁止实际联网或启动模型"))
            obj.start()
            self.addCleanup(obj.stop)
        res = run_pipeline(RunOptions(target=str(self.target), run_dir=str(self.run_dir), offline=True), self.cfg)
        self.assertTrue(res["ok"], res.get("error"))

        # 巡逻与方案槽位（含缺 status 的外链和 javascript: 外链，校验 M7）
        pk = res["report"]["profile"]["project_key"]
        save(self.records / "_projects" / pk / "patrol_state.json",
             baseline_run=self.run_dir.name, last_tracked="2026-12-17T03:00:00", last_wide_search="2026-12-10T03:00:00")
        save(self.run_dir / "patrol.json",
             baseline_run=self.run_dir.name, is_initial_baseline=False, incomplete=False,
             summary="发现 1 项依赖新版能力",
             changes=[
                 {
                     "id": "CHG-01", "decision": "act", "change_type": "new_release", "candidate_id": "C01",
                     "title": "<script>alert(1)</script> 新版本特性", "summary": "新版自带 TTL 缓存",
                     "ref": {"name": "xss-lib", "url": "javascript:alert(2)", "status": "verified"},
                 },
                 {
                     "id": "CHG-02", "decision": "watch", "change_type": "new_release", "candidate_id": "C02",
                     "title": "缺少 status 字段的参考",
                     "ref": {"name": "no-status", "url": "https://example.com/lib"},
                 },
             ])
        (self.run_dir / "plans").mkdir(exist_ok=True)
        (self.run_dir / "plans" / "001-C01.md").write_text("# 计划 001\n\n安全测试 `<img src=x onerror=alert(3)>`", "utf-8")
        save(self.run_dir / "plans" / "001-C01.json",
             id="001-C01", title="用 lru_cache 替换手写缓存", status="draft", candidate_id="C01",
             goal="移除手写缓存", files=["main.py"], license_conclusion="标准库无许可风险",
             refs=[{"name": "no-status-plan-ref", "url": "https://example.com/p"}],
             verify_commands=["python -m pytest"], stop_conditions=["测试失败即停止"],
             baseline_head="abc1234", content_digest="deadbeef12345678", md_file="plans/001-C01.md")

        # S4 测试用例 A：完整 run 后重跑 scan（report.json 仍在磁盘但 stages.report 已清除）
        self.stale_dir = self.records / "2026-12-17_030900_stale_after_rescan"
        shutil.copytree(self.run_dir, self.stale_dir)
        run_pipeline(RunOptions(command="scan", target=str(self.target), run_dir=str(self.stale_dir), offline=True), self.cfg)

        # S4 测试用例 B：仅跑 scan（无 report.json）
        self.scan_only_dir = self.records / "2026-12-17_030800_scan_only"
        run_pipeline(RunOptions(command="scan", target=str(self.target), run_dir=str(self.scan_only_dir), offline=True), self.cfg)

        # S4 测试用例 C：已完成 report 的历史旧版 report.json（仅 markdown/count）
        self.legacy_dir = self.records / "2026-12-17_030500_legacy"
        shutil.copytree(self.run_dir, self.legacy_dir)
        save(self.legacy_dir / "report.json", markdown="# 旧版报告\n", count=4)

        # M1 坏记录 A：counts.total = "unknown"；坏记录 B：截断 state.json
        self.bad_count_dir = self.records / "2026-12-17_030400_bad_count"
        shutil.copytree(self.run_dir, self.bad_count_dir)
        bad_rep = read(self.bad_count_dir / "report.json")
        bad_rep.pop("schema_version", None)
        bad_rep["counts"]["total"] = "unknown"
        save(self.bad_count_dir / "report.json", **bad_rep)

        self.corrupt_dir = self.records / "2026-12-17_030300_corrupt_state"
        self.corrupt_dir.mkdir(parents=True)
        (self.corrupt_dir / "state.json").write_text("{", "utf-8")

        # probe run（不应出现在面板主列表）
        probe_dir = self.records / "2026-12-17_031100_probe"
        run_pipeline(RunOptions.for_probe("npm", "lru cache", target=str(self.target), run_dir=str(probe_dir), offline=True), self.cfg)

        self.srv = PanelServer(("127.0.0.1", 0), self.cfg)
        self.port = self.srv.server_address[1]
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _stop_server(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.thread.join(timeout=3)

    def _get(self, path):
        with self.opener.open(f"http://127.0.0.1:{self.port}{path}", timeout=5) as resp:
            return resp.status, dict(resp.headers), resp.read()

    def test_security_headers_host_duplicate_all_methods_405_and_sandbox(self):
        # M4: ping 校验 record_root 同源
        self.assertTrue(ping(self.port, expected_root=self.records))
        self.assertFalse(ping(self.port, expected_root=self.work / "other_records"))

        code, headers, body = self._get("/api/ping")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)["app"], APP_ID)
        self.assertIn("default-src 'self'", headers["Content-Security-Policy"])
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(headers["Referrer-Policy"], "no-referrer")
        self.assertEqual(headers["Cache-Control"], "no-store")

        # Host DNS 重绑定与重复 Host 头一律 403
        for host_headers in ([f"evil.example:{self.port}"], [f"127.0.0.1:{self.port}", f"127.0.0.1:{self.port}"]):
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
            conn.putrequest("GET", "/api/runs", skip_host=True)
            for h in host_headers:
                conn.putheader("Host", h)
            conn.endheaders()
            self.assertEqual(conn.getresponse().status, 403)
            conn.close()

        # M6: 所有非 GET/HEAD 方法（含 OPTIONS/TRACE/自定义方法）一律返回 405 + Allow: GET, HEAD
        for method in ("POST", "PUT", "DELETE", "PATCH", "OPTIONS", "TRACE", "PROPFIND"):
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
            conn.request(method, "/api/runs")
            resp = conn.getresponse()
            self.assertEqual(resp.status, 405, method)
            self.assertEqual(resp.getheader("Allow"), "GET, HEAD", method)
            conn.close()

        # 路径穿越与非法后缀拦截
        rid = urllib.parse.quote(self.run_dir.name)
        for bad_path in ("../secret.txt", "..\\state.json", "/etc/passwd", "calls/x.py", "plans/../../x.json"):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                self._get(f"/api/file?id={rid}&path={urllib.parse.quote(bad_path)}")
            self.assertEqual(ctx.exception.code, 404, bad_path)

    def test_stale_report_hidden_corrupt_isolation_and_unified_links(self):
        # M1: 含坏 counts、截断 state.json 时 /api/runs 仍 200 正常返回
        code, _, raw = self._get("/api/runs")
        self.assertEqual(code, 200)
        runs_map = {r["id"]: r for r in json.loads(raw)["runs"]}
        self.assertIn(self.run_dir.name, runs_map)
        self.assertIn(self.bad_count_dir.name, runs_map)
        self.assertEqual(runs_map[self.bad_count_dir.name]["total_count"], 0)
        self.assertNotIn(self.corrupt_dir.name, runs_map)
        self.assertNotIn("2026-12-17_031100_probe", runs_map)

        # M1: 直接访问截断 state.json 返回 422 而非 500
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get(f"/api/run?id={urllib.parse.quote(self.corrupt_dir.name)}")
        self.assertEqual(ctx.exception.code, 422)

        # S4: 重跑 scan 后失效旧报告绝不展示，与 records.list_runs 保持一致
        rec_map = {r["run_id"]: r for r in list_runs(self.cfg)}
        self.assertFalse(rec_map[self.stale_dir.name]["has_report"])
        self.assertFalse(runs_map[self.stale_dir.name]["has_report"])
        _, _, raw_stale = self._get(f"/api/run?id={urllib.parse.quote(self.stale_dir.name)}")
        stale_view = json.loads(raw_stale)
        self.assertIsNone(stale_view["report"])
        self.assertTrue(stale_view["simulated"])
        self.assertIsNone(stale_view["files"]["report_md"])

        # S4: 仅跑 scan 时不动态拼装报告，且保留 simulated=True
        _, _, raw_scan = self._get(f"/api/run?id={urllib.parse.quote(self.scan_only_dir.name)}")
        scan_view = json.loads(raw_scan)
        self.assertIsNone(scan_view["report"])
        self.assertTrue(scan_view["simulated"])

        # S4: 已完成 report 的旧版 report.json 正常重建并保留 simulated=True
        _, _, raw_leg = self._get(f"/api/run?id={urllib.parse.quote(self.legacy_dir.name)}")
        leg = json.loads(raw_leg)
        self.assertEqual(len(leg["report"]["top3"]), 3)
        self.assertTrue(leg["simulated"])
        self.assertTrue(leg["report"]["simulated"])

        # S3 + M7: 续跑命令保留 --offline，缺 status 或 javascript: 外链严格 link_safe=False
        _, _, raw_run = self._get(f"/api/run?id={urllib.parse.quote(self.run_dir.name)}")
        view = json.loads(raw_run)
        self.assertIn("--offline", view["resume_cmd"])
        self.assertFalse(view["patrol"]["changes"][0]["ref"]["link_safe"])
        self.assertFalse(view["patrol"]["changes"][1]["ref"]["link_safe"])
        self.assertEqual(view["patrol"]["changes"][1]["ref"]["status"], "unverified")
        self.assertFalse(view["plans"][0]["refs"][0]["link_safe"])
        self.assertTrue(all("link_safe" in c for c in view["report"]["competitors"]))

        # M1: 记录根目录无权限时返回 200 + warning 而非 500
        with patch.object(Path, "iterdir", side_effect=PermissionError("denied")):
            code_p, _, raw_p = self._get("/api/runs")
        self.assertEqual(code_p, 200)
        self.assertIn("warning", json.loads(raw_p))

    def test_handoff_sleep_wake_grace_and_external_run_collision(self):
        # M8: 交接宽限期内系统休眠 400 秒，醒来后应补足 WAKE_GRACE 宽限等待心跳
        class FakeSrv:
            last_hit = 0.0
        fake_srv = FakeSrv()
        mono = [100.0]
        wall = [1000.0]
        ticks = [0]
        def fake_sleep(sec):
            ticks[0] += 1
            if ticks[0] == 1:
                mono[0] += 400.0
                wall[0] += 400.0
            else:
                mono[0] += sec
                wall[0] += sec
                if ticks[0] == 5:
                    fake_srv.last_hit = mono[0]
        ok = _after_window(fake_srv, 100.0, clock=lambda: mono[0], wall=lambda: wall[0], sleep=fake_sleep)
        self.assertTrue(ok)

        # 休眠醒来后超过 WAKE_GRACE 仍无心跳则干净退出
        fake_srv2 = FakeSrv()
        mono2, wall2, t2 = [100.0], [1000.0], [0]
        def fake_sleep2(sec):
            t2[0] += 1
            jump = 400.0 if t2[0] == 1 else sec
            mono2[0] += jump
            wall2[0] += jump
        ok2 = _after_window(fake_srv2, 100.0, clock=lambda: mono2[0], wall=lambda: wall2[0], sleep=fake_sleep2)
        self.assertFalse(ok2)

        # M4 + N2: 外部运行目录始终用稳定独立编号，不存在直接报错，URL 正确编码 & 特殊字符
        ext_run = self.work / "other_parent" / self.run_dir.name
        shutil.copytree(self.run_dir, ext_run)
        rid, extra = _resolve_initial_run(self.cfg, str(ext_run))
        self.assertIsNotNone(extra)
        self.assertTrue(rid.startswith("ext-"))
        self.assertNotEqual(rid, self.run_dir.name)
        # 外部路径不存在时直接报 ValueError，不误选本地同名目录
        with self.assertRaisesRegex(ValueError, "找不到指定的运行目录"):
            _resolve_initial_run(self.cfg, str(self.work / "missing_parent" / self.run_dir.name))
        # & 等特殊字符必须 URL 编码防前端 parseHash 截断
        self.assertEqual(panel_url(8772, "run A&B"), "http://127.0.0.1:8772/#run=run%20A%26B")

        # N3: 后端绝不把显式 link_safe=False 改回 True，也不把缺 status / unverified 竞品标 verified
        explicit_blocked = _normalize_ref({"name": "x", "url": "https://example.com", "status": "verified", "link_safe": False})
        self.assertFalse(explicit_blocked["link_safe"])
        self.assertIn("链接未核实", md_link(explicit_blocked))
        rep = build_report_data(
            {"name": "p", "files": 1, "lines": 1, "license": "MIT", "languages": {}, "plugins": [], "entries": [], "tests": [], "git": {"head": None, "dirty": False}, "dependencies": []},
            [],
            {"competitors": [
                {"name": "no-st", "url": "https://example.com/1"},
                {"name": "unv", "url": "https://example.com/2", "status": "unverified"},
            ], "comparisons": [
                {"name": "unv", "url": "https://example.com/2", "status": "verified", "difference": "d"},
            ], "cards": []},
            [],
        )
        for comp in rep["competitors"]:
            self.assertEqual(comp["status"], "unverified")
            self.assertFalse(comp["link_safe"])

        # N4: adopt_libraries 脏 id 类型与 is_dir() 权限错误不返回 500
        bad_adopt_dir = self.records / "2026-12-17_030200_bad_adopt"
        shutil.copytree(self.run_dir, bad_adopt_dir)
        ba_rep = read(bad_adopt_dir / "report.json")
        ba_rep.pop("schema_version", None)
        ba_rep["adopt_libraries"] = [{"id": ["unhashable"], "name": "x"}]
        save(bad_adopt_dir / "report.json", **ba_rep)
        code_ba, _, raw_ba = self._get("/api/runs")
        self.assertEqual(code_ba, 200)
        self.assertIn(bad_adopt_dir.name, {r["id"] for r in json.loads(raw_ba)["runs"]})

        with patch.object(Path, "is_dir", side_effect=PermissionError("denied")):
            code_id, _, raw_id = self._get("/api/runs")
        self.assertEqual(code_id, 200)
        self.assertIn("warning", json.loads(raw_id))

    def test_no_gosanke_import(self):
        for rel in ("optiscout/autoconfig.py", "optiscout/webui.py", "optiscout/cli.py", "optiscout_ui.pyw"):
            text = (ROOT / rel).read_text("utf-8")
            self.assertNotIn("import gosanke", text, rel)
            self.assertNotIn("from gosanke", text, rel)
