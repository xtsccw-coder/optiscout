import contextlib
import http.client
import importlib.machinery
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

from optiscout.autoconfig import build_local_config, detect_environment, ensure_local_config, find_agy
from optiscout.cli import error_info, main, normalize_argv
from optiscout.common import ROOT, merge, read, save, validate_config
from optiscout.patrol import dismiss_change, run_patrol
from optiscout.pipeline import BudgetExceeded, RunOptions, run_pipeline
from optiscout.plan import approve_plan, plan as create_plan, reject_plan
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

    def test_cmd_double_click_starts_panel_and_preserves_failure(self):
        if os.name != "nt":
            self.skipTest("仅 Windows")
        folder = self.work / "双击 & test!"
        folder.mkdir()
        shutil.copyfile(ROOT / "optiscout.cmd", folder / "optiscout.cmd")
        (folder / "optiscout.py").write_text(
            "import sys; print(sys.argv[1:]); sys.exit(17)", encoding="utf-8")
        result = subprocess.run(
            ["cmd.exe", "/d", "/c", r".\optiscout.cmd"], cwd=folder,
            env=dict(os.environ, OPTISCOUT_NO_PAUSE="1"), stdin=subprocess.DEVNULL,
            capture_output=True, timeout=10)
        self.assertEqual(result.stdout.strip(), b"['web']")
        self.assertEqual(result.returncode, 17)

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

        def launch_cmd(script, *args):
            # /s /c 会剥掉命令首尾的一对引号。另包一层，保留脚本和参数各自的引号。
            command = " ".join(f'"{arg}"' for arg in (ROOT / script, *args))
            return f'cmd.exe /d /v:off /s /c "{command}"'

        # 绝对路径调用 optiscout.cmd + 含特殊字符目录 + --offline --config --json：零 pause、完整透传、退出码 0
        proc = subprocess.run(
            launch_cmd("optiscout.cmd", weird_proj, "--run-dir", run_dir, "--offline", "--config", cfg_path, "--json"),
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
            launch_cmd("optiscout.cmd", "./no_such_dir_cmd_test", "--json"),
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
            launch_cmd("optiscout.cmd", weird_proj),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            env=env_no_py,
            timeout=15,
        )
        self.assertEqual(proc_9009.returncode, 9009)

        # 独立拖拽脚本在 OPTISCOUT_NO_PAUSE=1 下同样真实透传非零退出码
        env_drop = dict(os.environ, OPTISCOUT_NO_PAUSE="1")
        proc_drop = subprocess.run(
            launch_cmd("optiscout-drop.cmd", "./no_such_drop_dir"),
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
        for name in ("optiscout.search.get_json", "optiscout.search.fetch_json", "optiscout.search.run_process",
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
        self.assertIn("共扫描 project", md_text)
        self.assertNotIn("## 一句话结论", md_text)
        self.assertIn("## 优先建议", md_text)
        self.assertIn("【可用现成库替代：functools.lru\\_cache】", md_text)
        self.assertIn("## 可用现成库替代", md_text)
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
        # Linux 默认不注册 .pyw，仍应覆盖无控制台时的日志与脱敏逻辑。
        loader = importlib.machinery.SourceFileLoader("optiscout_ui_mod", str(ROOT / "optiscout_ui.pyw"))
        spec = importlib.util.spec_from_loader(loader.name, loader)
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
        for name in ("optiscout.search.get_json", "optiscout.search.fetch_json", "optiscout.search.run_process",
                     "optiscout.backends.run_process", "optiscout.backends.magpie"):
            obj = patch(name, side_effect=AssertionError("禁止实际联网或启动模型"))
            obj.start()
            self.addCleanup(obj.stop)

    def test_unverified_agy_is_never_auto_selected(self):
        with patch("optiscout.autoconfig.os.name", "posix"), \
                patch("optiscout.autoconfig.shutil.which", return_value="/bin/agy"):
            self.assertEqual(find_agy(), "")
        with patch("optiscout.autoconfig.find_agy", return_value="agy.exe"), \
                patch("optiscout.autoconfig.find_codex", return_value="codex"), \
                patch("optiscout.autoconfig.google_signed") as verify, \
                patch("optiscout.autoconfig.listening", return_value=False):
            detected = detect_environment(check_signature=False)
        verify.assert_not_called()
        self.assertFalse(detected["antigravity"]["signed"])
        self.assertFalse(detected["antigravity"]["available"])
        self.assertNotIn("antigravity", build_local_config(detected)[0]["roles"].values())

    def test_dual_single_claude_magpie_excluded_and_concurrent_race(self):
        self.enterContext(patch("optiscout.autoconfig.shutil.which", return_value=None))
        fake_codex = str(self.put("codex.exe", "stub"))
        fake_agy = str(self.put("agy.exe", "stub"))
        fake_claude = str(self.put("claude.exe", "stub"))
        target = self.work / "config.local.json"

        # 1) 双后端（codex_exec + claude）生成合法配置，L3: existed_before=False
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
        self.assertEqual(written["roles"]["scout_analyst"], "codex_exec")
        self.assertEqual(written["roles"]["reviewer"], "claude")
        self.assertIn("claude", written["backends"])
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
                patch("optiscout.autoconfig.find_claude", return_value=""), \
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
                patch("optiscout.autoconfig.find_claude", return_value=""), \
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
        for name in ("optiscout.search.get_json", "optiscout.search.fetch_json", "optiscout.search.run_process",
                     "optiscout.backends.run_process", "optiscout.backends.magpie"):
            obj = patch(name, side_effect=AssertionError("禁止实际联网或启动模型"))
            obj.start()
            self.addCleanup(obj.stop)
        res = run_pipeline(RunOptions(target=str(self.target), run_dir=str(self.run_dir), offline=True), self.cfg)
        self.assertTrue(res["ok"], res.get("error"))

        # 巡逻与方案槽位（含缺 status 的外链和 javascript: 外链，校验 M7）
        pk = res["report"]["profile"]["project_key"]
        save(self.records / "_projects" / pk / "patrol_state.simulated.offline.json",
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

        # S3 + M7: 续跑命令保留 --offline，缺 status 或 javascript: 外链严格 link_safe=False；batch2_ready 全解锁
        _, _, raw_run = self._get(f"/api/run?id={urllib.parse.quote(self.run_dir.name)}")
        view = json.loads(raw_run)
        self.assertEqual(view["batch2_ready"], {"plan": True, "patrol": True, "approve": True})
        self.assertIn("--offline", view["resume_cmd"])
        self.assertFalse(view["patrol"]["changes"][0]["ref"]["link_safe"])
        self.assertFalse(view["patrol"]["changes"][1]["ref"]["link_safe"])
        self.assertEqual(view["patrol"]["changes"][1]["ref"]["status"], "unverified")
        self.assertFalse(view["plans"][0]["refs"][0]["link_safe"])
        self.assertTrue(all("link_safe" in c for c in view["report"]["competitors"]))

        # M1: 记录根目录无权限时返回 200 + warning 而非 500
        with patch("optiscout.webui.os.scandir", side_effect=PermissionError("denied")):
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

    def test_batch2_end_to_end_patrol_plan_approve_reject_drift_and_readonly(self):
        # 端到端由真实第二批离线引擎生成 patrol / plan / approve / reject / dismiss / 漂移失效并喂入只读 WebUI
        b2_target = self.work / "b2_project"
        shutil.copytree(FIX / "sample_project", b2_target)
        cfg = json.loads(json.dumps(self.cfg))
        cfg_file = self.work / "b2_cfg.json"
        save(cfg_file, **cfg)

        # 1) 首次巡逻建基线（不推送提醒）
        init_res = run_patrol(
            RunOptions(command="patrol", target=str(b2_target), offline=True, config=str(cfg_file)),
            cfg,
        )
        self.assertTrue(init_res["ok"], init_res.get("error"))
        init_id = Path(init_res["run_dir"]).name
        code, _, raw_init = self._get(f"/api/run?id={urllib.parse.quote(init_id)}")
        self.assertEqual(code, 200)
        init_view = json.loads(raw_init)
        self.assertEqual(init_view["kind"], "patrol")
        self.assertTrue(init_view["patrol"]["is_initial_baseline"])
        self.assertFalse(init_view["patrol"]["incomplete"])
        self.assertEqual(init_view["patrol"]["changes"], [])

        # 2) 依赖版本升级 + 预算 0 -> 未查完（绝不报“无变化”，提供带 --run-dir 的巡逻续跑命令）
        cfg["search"]["fixtures"]["pypi"]["tenacity"][0]["version"] = "2.0"
        save(cfg_file, **cfg)
        partial_dir = self.records / "2026-12-17_041500_patrol_b2"
        partial_res = run_patrol(
            RunOptions(command="patrol", target=str(b2_target), run_dir=str(partial_dir), offline=True, config=str(cfg_file)),
            cfg,
            max_calls=0,
        )
        self.assertEqual(partial_res["status"], "partial")
        _, _, raw_part = self._get(f"/api/run?id={urllib.parse.quote(partial_dir.name)}")
        part_view = json.loads(raw_part)
        self.assertEqual(part_view["status"], "partial")
        self.assertTrue(part_view["patrol"]["incomplete"])
        self.assertNotIn("无变化", part_view["patrol"]["summary"])
        self.assertIn("optiscout patrol", part_view["resume_cmd"])
        self.assertIn("--run-dir", part_view["resume_cmd"])
        self.assertIn("--offline", part_view["resume_cmd"])
        for ch in part_view["patrol"]["changes"]:
            self.assertEqual(ch["next_cmd"], "")
            self.assertEqual(ch["dismiss_cmd"], "")

        # 3) 断点续跑完成巡逻 -> P01 act 变化 + 已核实链接 + 真实 plan/dismiss 命令
        done_res = run_patrol(
            RunOptions(command="patrol", target=str(b2_target), run_dir=str(partial_dir), offline=True, config=str(cfg_file)),
            cfg,
            max_calls=2,
        )
        self.assertTrue(done_res["ok"], done_res.get("error"))
        _, _, raw_done = self._get(f"/api/run?id={urllib.parse.quote(partial_dir.name)}")
        done_view = json.loads(raw_done)
        self.assertEqual(done_view["status"], "done")
        self.assertFalse(done_view["patrol"]["incomplete"])
        p01 = done_view["patrol"]["changes"][0]
        self.assertEqual(p01["id"], "P01")
        self.assertEqual(p01["decision"], "act")
        self.assertTrue(p01["ref"]["link_safe"])
        self.assertIn("--from-patrol P01", p01["next_cmd"])
        self.assertIn("dismiss P01", p01["dismiss_cmd"])
        self.assertEqual(done_view["files"]["patrol_md"], "patrol.md")

        # 4) 从 P01 生成真实任务书 -> pending -> approve -> approved -> reject -> rejected -> approve -> 漂移 stale
        doc = create_plan(partial_dir, from_patrol="P01", cfg=cfg)
        pid = doc["id"]
        _, _, raw_p1 = self._get(f"/api/run?id={urllib.parse.quote(partial_dir.name)}")
        v_p1 = json.loads(raw_p1)
        pl = v_p1["plans"][0]
        self.assertEqual(pl["id"], pid)
        self.assertEqual(pl["status"], "pending")
        self.assertEqual(pl["effective_status"], "pending")
        self.assertEqual(pl["patrol_change_id"], "P01")
        self.assertIn(f"optiscout approve {pid} --run-dir", pl["approve_cmd"])
        self.assertIn(f"optiscout reject {pid}", pl["reject_cmd"])
        self.assertTrue(all(r["link_safe"] for r in pl["refs"]))
        stamp_pending = v_p1["stamp"]

        # 批准后 plan_approvals.json 触发 stamp 变化，WebUI 实时展示 approved 且可读任务书和账本
        approve_plan(partial_dir, pid)
        _, _, raw_p2 = self._get(f"/api/run?id={urllib.parse.quote(partial_dir.name)}&stamp={urllib.parse.quote(stamp_pending)}")
        v_p2 = json.loads(raw_p2)
        self.assertNotIn("unchanged", v_p2)
        self.assertEqual(v_p2["plans"][0]["status"], "approved")
        self.assertTrue(bool(v_p2["plans"][0]["decided_at"]))
        self.assertEqual(v_p2["files"]["plan_approvals_json"], "plan_approvals.json")
        code_md, _, _ = self._get(f"/api/file?id={urllib.parse.quote(partial_dir.name)}&path={urllib.parse.quote(pl['md_file'])}")
        self.assertEqual(code_md, 200)
        code_ap, _, _ = self._get(f"/api/file?id={urllib.parse.quote(partial_dir.name)}&path=plan_approvals.json")
        self.assertEqual(code_ap, 200)

        # 驳回后展示 rejected 与驳回理由
        reject_plan(partial_dir, pid, "先补单测")
        _, _, raw_p3 = self._get(f"/api/run?id={urllib.parse.quote(partial_dir.name)}")
        v_p3 = json.loads(raw_p3)
        self.assertEqual(v_p3["plans"][0]["status"], "rejected")
        self.assertEqual(v_p3["plans"][0]["reject_reason"], "先补单测")
        self.assertEqual(v_p3["plans"][0]["stale_reason"], "")

        # L3: 重新批准后修改目标项目文件 -> 即使带旧 stamp，2 秒轮询也能即时感知基线漂移 stale
        approve_plan(partial_dir, pid)
        _, _, raw_ok = self._get(f"/api/run?id={urllib.parse.quote(partial_dir.name)}")
        stamp_approved = json.loads(raw_ok)["stamp"]
        (b2_target / "main.py").write_text("print('drifted')\n", encoding="utf-8")
        _, _, raw_p4 = self._get(
            f"/api/run?id={urllib.parse.quote(partial_dir.name)}&stamp={urllib.parse.quote(stamp_approved)}"
        )
        v_p4 = json.loads(raw_p4)
        self.assertNotIn("unchanged", v_p4)
        self.assertEqual(v_p4["plans"][0]["status"], "stale")
        self.assertIn("基线已漂移", v_p4["plans"][0]["stale_reason"])
        self.assertFalse(v_p4["plans"][0]["can_approve"])
        self.assertEqual(v_p4["plans"][0]["approve_cmd"], "")

        # M7: 在删除 .md 之前复制 .md 完整的独立样本测试 tamper_warning（绝不借缺 .md 过关！）
        tamper_dir = self.records / "2026-12-17_041600_tampered_b2"
        shutil.copytree(partial_dir, tamper_dir)
        self.assertTrue((tamper_dir / pl["md_file"]).is_file())
        t_state = read(tamper_dir / "state.json")
        t_state.pop("schema_version", None)
        t_state["tamper_warning"] = {"changed": ["main.py"]}
        save(tamper_dir / "state.json", **t_state)
        _, _, raw_tam = self._get(f"/api/run?id={urllib.parse.quote(tamper_dir.name)}")
        v_tam = json.loads(raw_tam)
        self.assertTrue(v_tam["tamper_warning"])
        self.assertEqual(v_tam["patrol"]["changes"][0]["next_cmd"], "")
        self.assertEqual(v_tam["patrol"]["changes"][0]["dismiss_cmd"], "")
        self.assertEqual(v_tam["plans"][0]["md_file"], pl["md_file"])
        self.assertFalse(v_tam["plans"][0]["can_approve"])
        self.assertEqual(v_tam["plans"][0]["approve_cmd"], "")

        # M2 + L4: 复制运行目录后重建命令指向当前目录，且驳回命令用自然中文“暂不需要”（绝不出现 <理由>）
        copied_dir = self.records / "2026-12-17_041650_copied_patrol"
        shutil.copytree(partial_dir, copied_dir)
        _, _, raw_cp = self._get(f"/api/run?id={urllib.parse.quote(copied_dir.name)}")
        v_cp = json.loads(raw_cp)
        p01_cp = v_cp["patrol"]["changes"][0]
        self.assertIn(str(copied_dir), p01_cp["next_cmd"])
        self.assertNotIn(str(partial_dir), p01_cp["next_cmd"])
        self.assertIn(str(copied_dir), p01_cp["dismiss_cmd"])
        self.assertNotIn(str(partial_dir), p01_cp["dismiss_cmd"])
        self.assertIn('"暂不需要"', p01_cp["dismiss_cmd"])
        self.assertNotIn("<理由>", p01_cp["dismiss_cmd"])

        # B2-L2 + M3: 缺失 .md 时不展示无法成功的 approve_cmd，仍保留可执行的 reject_cmd
        (partial_dir / pl["md_file"]).unlink()
        _, _, raw_p5 = self._get(f"/api/run?id={urllib.parse.quote(partial_dir.name)}")
        v_p5 = json.loads(raw_p5)
        self.assertEqual(v_p5["plans"][0]["status"], "stale")
        self.assertFalse(v_p5["plans"][0]["can_approve"])
        self.assertTrue(v_p5["plans"][0]["can_reject"])
        self.assertEqual(v_p5["plans"][0]["approve_cmd"], "")
        self.assertIn(f"optiscout reject {pid}", v_p5["plans"][0]["reject_cmd"])

        # 5) 驳回巡逻变化 P01 -> 展示 dismissed + dismiss_reason，清空不再可用的定方案与驳回按钮；
        #    M3: 来源已驳回的计划即使 .md 存在也不可批准（can_approve=False）
        dismiss_change("P01", "暂不升级", cfg=cfg, run_dir=copied_dir)
        _, _, raw_dis = self._get(f"/api/run?id={urllib.parse.quote(copied_dir.name)}")
        v_dis = json.loads(raw_dis)
        p01_dis = v_dis["patrol"]["changes"][0]
        self.assertTrue(p01_dis["dismissed"])
        self.assertEqual(p01_dis["dismiss_reason"], "暂不升级")
        self.assertEqual(p01_dis["next_cmd"], "")
        self.assertEqual(p01_dis["dismiss_cmd"], "")
        self.assertEqual(v_dis["plans"][0]["status"], "stale")
        self.assertFalse(v_dis["plans"][0]["can_approve"])
        self.assertEqual(v_dis["plans"][0]["approve_cmd"], "")
        self.assertTrue(v_dis["plans"][0]["can_reject"])

        # L2: patrol_checkpoint.json 纳入右栏文件映射并可读
        self.assertEqual(v_dis["files"]["patrol_checkpoint_json"], "patrol_checkpoint.json")
        code_cp, _, _ = self._get(f"/api/file?id={urllib.parse.quote(copied_dir.name)}&path=patrol_checkpoint.json")
        self.assertEqual(code_cp, 200)

        # 6) 严格只读验证：面板全部 GET + 写方法拒收期间，磁盘零新增/零改动
        def snap():
            return {p: (p.stat().st_mtime_ns, p.stat().st_size) for p in self.records.rglob("*") if p.is_file()}
        before = snap()
        self._get("/api/runs")
        self._get(f"/api/run?id={urllib.parse.quote(copied_dir.name)}")
        self._get(f"/api/file?id={urllib.parse.quote(copied_dir.name)}&path=patrol.md")
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("POST", f"/api/run?id={urllib.parse.quote(copied_dir.name)}")
        self.assertEqual(conn.getresponse().status, 405)
        conn.close()
        self.assertEqual(snap(), before)

        # 7) 确认已彻底移除前端/后端“第二批开放”禁用占位文案，且未完成提示无“无变化”字样
        app_js = (ROOT / "optiscout" / "static" / "app.js").read_text("utf-8")
        self.assertNotIn("第二批开放", app_js)
        self.assertNotIn("Coming in Batch 2", app_js)
        self.assertNotIn("无变化", app_js)
        self.assertNotIn("no changes", app_js.lower())

    def test_rework_gates_s1_s2_m1_m3_m5_m6_l1(self):
        # S2: 离线+指定配置的普通 run 生成新巡逻命令时，必须保留 --offline 与 --config
        cfg_file = self.work / "rework_cfg.json"
        save(cfg_file, **self.cfg)
        off_run = self.records / "2026-12-17_042000_offline_patrol_cmd"
        res = run_pipeline(
            RunOptions(target=str(self.target), run_dir=str(off_run), offline=True, config=str(cfg_file)),
            self.cfg,
        )
        self.assertTrue(res["ok"])
        _, _, raw_off = self._get(f"/api/run?id={urllib.parse.quote(off_run.name)}")
        v_off = json.loads(raw_off)
        self.assertIn("optiscout patrol", v_off["patrol_cmd"])
        self.assertIn("--offline", v_off["patrol_cmd"])
        self.assertIn("--config", v_off["patrol_cmd"])
        self.assertIn(str(cfg_file.resolve()), v_off["patrol_cmd"])

        # S1: 有有效报告但运行切回 running 时，行动卡片 next_cmd 必须清空
        run_active = self.records / "2026-12-17_042100_running_with_report"
        shutil.copytree(off_run, run_active)
        st_run = read(run_active / "state.json")
        st_run.pop("schema_version", None)
        st_run["status"] = "running"
        save(run_active / "state.json", **st_run)
        _, _, raw_act = self._get(f"/api/run?id={urllib.parse.quote(run_active.name)}")
        v_act = json.loads(raw_act)
        self.assertEqual(v_act["status"], "running")
        self.assertTrue(all(item["next_cmd"] == "" for item in v_act["report"]["top3"]))
        self.assertTrue(all(item["next_cmd"] == "" for item in v_act["report"]["items"]))

        # M3: 计划 JSON 截断、账本损坏、目标目录缺失均返 200+stale 且精确剥夺无法执行的命令
        p_plan = create_plan(off_run, only="C02", cfg=self.cfg)
        pid = p_plan["id"]
        # (a) 计划 JSON 截断 -> can_approve=False, can_reject=False
        trunc_dir = self.records / "2026-12-17_042200_trunc_plan"
        shutil.copytree(off_run, trunc_dir)
        (trunc_dir / "plans" / f"{pid}.json").write_text("{", encoding="utf-8")
        _, _, raw_tr = self._get(f"/api/run?id={urllib.parse.quote(trunc_dir.name)}")
        v_tr = json.loads(raw_tr)
        self.assertEqual(v_tr["plans"][0]["status"], "stale")
        self.assertFalse(v_tr["plans"][0]["can_approve"])
        self.assertFalse(v_tr["plans"][0]["can_reject"])
        self.assertEqual(v_tr["plans"][0]["approve_cmd"], "")
        self.assertEqual(v_tr["plans"][0]["reject_cmd"], "")

        # (b) 审批账本损坏 -> can_approve=False, can_reject=False
        bad_ledger = self.records / "2026-12-17_042210_bad_ledger"
        shutil.copytree(off_run, bad_ledger)
        (bad_ledger / "plan_approvals.json").write_text("{broken", encoding="utf-8")
        _, _, raw_bl = self._get(f"/api/run?id={urllib.parse.quote(bad_ledger.name)}")
        v_bl = json.loads(raw_bl)
        self.assertEqual(v_bl["plans"][0]["status"], "stale")
        self.assertFalse(v_bl["plans"][0]["can_approve"])
        self.assertFalse(v_bl["plans"][0]["can_reject"])

        # (c) 目标目录缺失 -> can_approve=False（不可重批），仍可 reject
        gone_dir = self.records / "2026-12-17_042220_missing_target"
        shutil.copytree(off_run, gone_dir)
        gs = read(gone_dir / "state.json")
        gs.pop("schema_version", None)
        gs["target"] = str(self.work / "deleted_project_xyz")
        save(gone_dir / "state.json", **gs)
        _, _, raw_gt = self._get(f"/api/run?id={urllib.parse.quote(gone_dir.name)}")
        v_gt = json.loads(raw_gt)
        self.assertEqual(v_gt["plans"][0]["status"], "stale")
        self.assertFalse(v_gt["plans"][0]["can_approve"])
        self.assertEqual(v_gt["plans"][0]["approve_cmd"], "")
        self.assertTrue(v_gt["plans"][0]["can_reject"])

        # M1 + M5 + M6 + L1: 巡逻 5 态（running / dry / corrupt / incomplete 去“无变化” / done + 21 修改文件真实计数）
        # (1) 首次预演 dry patrol -> patrol_state="dry", is_initial_baseline=False
        dry_proj = self.work / "dry_patrol_proj"
        shutil.copytree(FIX / "sample_project", dry_proj)
        dry_dir = self.records / "2026-12-17_042300_patrol_dry"
        run_patrol(
            RunOptions(command="patrol", target=str(dry_proj), run_dir=str(dry_dir), offline=True, dry_run=True, config=str(cfg_file)),
            self.cfg,
        )
        _, _, raw_dry = self._get(f"/api/run?id={urllib.parse.quote(dry_dir.name)}")
        v_dry = json.loads(raw_dry)
        self.assertEqual(v_dry["patrol"]["patrol_state"], "dry")
        self.assertFalse(v_dry["patrol"]["is_initial_baseline"])
        self.assertIn("--dry-run", v_dry["patrol_cmd"])

        # (2) 巡逻 running -> patrol_state="running", incomplete=False
        prun_dir = self.records / "2026-12-17_042310_patrol_running"
        shutil.copytree(dry_dir, prun_dir)
        prs = read(prun_dir / "state.json")
        prs.pop("schema_version", None)
        prs.update(status="running", dry=False, incomplete=True)
        prs["stages"]["patrol"]["status"] = "running"
        save(prun_dir / "state.json", **prs)
        _, _, raw_pr = self._get(f"/api/run?id={urllib.parse.quote(prun_dir.name)}")
        v_pr = json.loads(raw_pr)
        self.assertEqual(v_pr["patrol"]["patrol_state"], "running")
        self.assertFalse(v_pr["patrol"]["incomplete"])

        # (3) 巡逻已完成但 patrol.json 截断 -> patrol_state="corrupt"（绝不误显正常完成）
        pcor_dir = self.records / "2026-12-17_042320_patrol_corrupt"
        shutil.copytree(dry_dir, pcor_dir)
        pcs = read(pcor_dir / "state.json")
        pcs.pop("schema_version", None)
        pcs.update(status="done", dry=False, incomplete=False)
        save(pcor_dir / "state.json", **pcs)
        (pcor_dir / "patrol.json").write_text("{truncated", encoding="utf-8")
        _, _, raw_pc = self._get(f"/api/run?id={urllib.parse.quote(pcor_dir.name)}")
        v_pc = json.loads(raw_pc)
        self.assertEqual(v_pc["patrol"]["patrol_state"], "corrupt")
        self.assertTrue(v_pc["patrol"]["patrol_corrupt"])

        # (4) M1 缺 status 不给 plan 命令 + M6 incomplete 清洗条目摘要中的“无变化” + L1 21 修改文件保留真实总数
        pmix_dir = self.records / "2026-12-17_042330_patrol_m1_m6_l1"
        shutil.copytree(dry_dir, pmix_dir)
        pms = read(pmix_dir / "state.json")
        pms.pop("schema_version", None)
        pms.update(status="done", dry=False, incomplete=False)
        save(pmix_dir / "state.json", **pms)
        save(
            pmix_dir / "patrol.json",
            baseline_run=str(pmix_dir),
            is_initial_baseline=False,
            incomplete=False,
            summary="发现 1 条待核实变化",
            project_changes={
                "head_changed": True,
                "deps_changed": False,
                "added": [],
                "modified": [f"f{i}.py" for i in range(21)],
                "deleted": [],
            },
            changes=[{
                "id": "P01",
                "decision": "act",
                "change_type": "new_version",
                "candidate_id": "C03",
                "candidate_key": "k",
                "ref_uid": "pypi:tenacity",
                "title": "缺 status 字段的变化",
                "summary": "测试缺 status",
                "candidate": {"id": "C03", "stable_key": "k", "status": "verified"},
                "card": {"id": "C03", "status": "verified", "refs": []},
                "ref": {"name": "tenacity", "url": "https://pypi.org/project/tenacity/", "status": "verified"},
            }],
        )
        _, _, raw_pm = self._get(f"/api/run?id={urllib.parse.quote(pmix_dir.name)}")
        v_pm = json.loads(raw_pm)
        # M1: 缺失 status 时绝不生成 plan --from-patrol
        self.assertEqual(v_pm["patrol"]["changes"][0]["next_cmd"], "")
        # L1: 列表截断至 20 但 modified_count 保留真实 21
        self.assertEqual(len(v_pm["patrol"]["project_changes"]["modified"]), 20)
        self.assertEqual(v_pm["patrol"]["project_changes"]["modified_count"], 21)

        # M6: incomplete=True 的真实未查完巡逻，连条目摘要与顶层 summary 的“无变化”一并清洗
        pms_part = read(pmix_dir / "state.json")
        pms_part.pop("schema_version", None)
        pms_part.update(status="partial", incomplete=True)
        save(pmix_dir / "state.json", **pms_part)
        save(
            pmix_dir / "patrol.json",
            baseline_run=str(pmix_dir),
            is_initial_baseline=False,
            incomplete=True,
            summary="局部无变化",
            changes=[{
                "id": "P01",
                "decision": "watch",
                "change_type": "new_version",
                "title": "条目无变化提示",
                "summary": "本项无变化 / no changes",
            }],
        )
        _, _, raw_m6 = self._get(f"/api/run?id={urllib.parse.quote(pmix_dir.name)}")
        v_m6 = json.loads(raw_m6)
        self.assertEqual(v_m6["patrol"]["patrol_state"], "incomplete")
        self.assertNotIn("无变化", v_m6["patrol"]["summary"])
        self.assertNotIn("无变化", v_m6["patrol"]["changes"][0]["summary"])
        self.assertNotIn("no changes", v_m6["patrol"]["changes"][0]["summary"].lower())

    def test_app_js_s1_drawer_and_running_tamper_transitions(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("未安装 node，跳过离线 JS 抽屉状态切换测试")
        script = r"""
const fs = require("node:fs");
const vm = require("node:vm");
const code = fs.readFileSync(process.argv[1], "utf8");
function makeEl(id = "") {
  const attrs = {}, classes = new Set();
  return {
    id, innerHTML: "", textContent: "", value: "", hidden: false, dataset: {},
    classList: { add: (c) => classes.add(c), remove: (c) => classes.delete(c), toggle: (c, f) => (f ? classes.add(c) : classes.delete(c)), contains: (c) => classes.has(c) },
    setAttribute: (k, v) => { attrs[k] = String(v); }, getAttribute: (k) => attrs[k],
    addEventListener: () => {}, querySelector: () => makeEl(), querySelectorAll: () => [],
  };
}
const els = Object.fromEntries(["projFilter","runs","runSel","head","stepper","banner","tabs","view","rail","toast","scrim","drawer","drawerHead","drawerTabs","drawerBody","conn","q"].map((k) => [k, makeEl(k)]));
const listeners = {}, intervals = [];
let failRead = false;
let listing = "r1", listPolls = 0, detailPolls = 0, hidden = false;
const listReply = (url) => {
  listPolls++;
  if (url === "/api/runs?stamp=" + listing) return { unchanged: true };
  return { stamp: listing, runs: [{ id: listing, project_key: "p", project_name: "demo", target: "T",
    created: "2026-12-17T05:00:00", status: cur.status, kind: "run", has_report: !!cur.report }], projects: [] };
};
const item = {
  id: "C02", title: "去重", category: "performance", category_label: "性能",
  verdict: "adapt_implementation", verdict_label: "借鉴实现", status: "verified",
  impact: { level: "high" }, effort: "low", risk: "med",
  problem: "慢", expected_gain: "快", cost: "低", locations: ["main.py:1"],
  evidence: "x", verify: "pytest", reason: "ok", issues: [], refs: [], next_cmd: 'optiscout plan "R" --only C02',
};
let cur = {
  id: "r1", stamp: "s1", kind: "run", project_name: "demo", target: "T", created: "2026-12-17T05:00:00",
  status: "done", stages: { scan: { status: "done" }, scout: { status: "done" }, report: { status: "done" } },
  progress: {}, simulated: false, dry: false, tamper_warning: false,
  resume_cmd: 'optiscout run "T" --run-dir "R"', patrol_cmd: 'optiscout patrol "T" --offline',
  state: { status: "done", incomplete: false }, events: [], profile: { languages: {} },
  report: { summary: "ok", counts: { total: 1 }, items: [item], top3: [item], adopt_libraries: [], competitors: [], unverified: [], rejected: [] },
  patrol: { available: false, patrol_state: "none", changes: [] }, plans: [], files: {},
};
vm.runInNewContext(code, {
  console, encodeURIComponent, decodeURIComponent, JSON, Set, Map, Math, Number, String, Boolean, Array, Object, RegExp, Error, AbortController,
  localStorage: { getItem: () => null, setItem: () => {} }, navigator: { language: "zh-CN" },
  location: { hash: "#run=r1" }, history: { replaceState: () => {} },
  setTimeout: () => 1, clearTimeout: () => {}, setInterval: (fn, ms) => (intervals.push({ fn, ms }), intervals.length),
  fetch: async (url) => ({
    ok: !failRead, status: failRead ? 422 : 200,
    json: async () => url.startsWith("/api/runs") ? listReply(url) : (detailPolls++, cur),
  }),
  document: { get hidden() { return hidden; }, title: "", documentElement: { dataset: {}, lang: "zh-CN" }, querySelector: (s) => (s.startsWith("#") ? els[s.slice(1)] : makeEl()), querySelectorAll: () => [], addEventListener: (ev, fn) => { listeners[ev] = fn; } },
  window: { addEventListener: () => {} },
});
(async () => {
  await new Promise((r) => setTimeout(r, 30));
  if (!els.view.innerHTML.includes('data-act="copy"')) throw new Error("done card missing copy");
  const first = els.view.innerHTML;
  await intervals[0].fn();
  if (listPolls !== 2 || els.view.innerHTML !== first) throw new Error("unchanged list lost the current view");
  const detailsBefore = detailPolls;
  hidden = true;
  listeners.visibilitychange();
  for (const timer of intervals) await timer.fn();
  await new Promise((r) => setImmediate(r));
  if (listPolls !== 2 || detailPolls !== detailsBefore) throw new Error("hidden tab still queried records");
  hidden = false;
  listeners.visibilitychange();
  await new Promise((r) => setImmediate(r));
  if (listPolls !== 3 || detailPolls !== detailsBefore + 1) throw new Error("visible tab did not refresh immediately");
  listing = "other";
  await intervals[0].fn();
  await new Promise((r) => setImmediate(r));
  if (!els.view.innerHTML.includes("找不到这条运行记录") || !els.view.innerHTML.includes("r1") ||
      els.view.innerHTML.includes('data-act="copy"')) throw new Error("switched to another project after deletion");
  listing = "r1";
  await intervals[0].fn();
  await new Promise((r) => setImmediate(r));
  if (!els.view.innerHTML.includes('data-act="copy"')) throw new Error("restored run did not reopen");
  listeners.click({ target: { closest: () => ({ disabled: false, dataset: { act: "item", id: "C02" } }) } });
  if (!els.drawer.classList.contains("open") || !els.drawerBody.innerHTML.includes('data-act="copy"')) throw new Error("done drawer missing copy");
  cur = { ...cur, stamp: "s2", status: "running", state: { status: "running", incomplete: false } };
  await intervals[1].fn();
  if (els.view.innerHTML.includes('data-act="copy"') || els.drawerBody.innerHTML.includes('data-act="copy"')) throw new Error("running leaked copy");
  cur = { ...cur, stamp: "s3", status: "done", tamper_warning: true, tamper_detail: { changed: ["main.py"] }, state: { status: "done", incomplete: false, tamper_warning: { changed: ["main.py"] } } };
  await intervals[1].fn();
  if (els.view.innerHTML.includes('data-act="copy"') || els.drawerBody.innerHTML.includes('data-act="copy"')) throw new Error("tamper leaked copy");
  cur = { ...cur, stamp: "s4", report: null };
  await intervals[1].fn();
  if (els.drawer.classList.contains("open")) throw new Error("stale drawer not closed");
  cur = { ...cur, stamp: "s5", status: "partial", tamper_warning: false, error: { message: "\u5c40\u90e8\u65e0\u53d8\u5316 / no changes" }, state: { status: "partial", incomplete: true } };
  await intervals[1].fn();
  if (els.banner.innerHTML.includes("\u65e0\u53d8\u5316") || els.banner.innerHTML.toLowerCase().includes("no changes")) throw new Error("partial banner leaked no-change text");
  // 新记录尚未返回时不应保留旧记录的命令。损坏响应也必须撤下操作，恢复后可以重绘。
  cur = { ...cur, stamp: "s6", status: "done", state: {status: "done"}, report: {items: [item], top3: [item]} };
  await intervals[1].fn();
  if (!els.view.innerHTML.includes('data-act="copy"')) throw new Error("missing recovered action");
  listeners.click({ target: { closest: () => ({ dataset: { act: "select", id: "r2" } }) } });
  if (els.view.innerHTML.includes('data-act="copy"')) throw new Error("previous run action during switch");
  await new Promise((r) => setImmediate(r));
  if (!els.view.innerHTML.includes('data-act="copy"')) throw new Error("new run did not load");
  failRead = true;
  await intervals[1].fn();
  if (els.view.innerHTML.includes('data-act="copy"')) throw new Error("invalid run leaked action");
  failRead = false;
  await intervals[1].fn();
  if (!els.view.innerHTML.includes('data-act="copy"')) throw new Error("recovery failed");
  console.log("OK");
})().catch((err) => { console.error(err); process.exit(1); });
"""
        proc = subprocess.run(
            [node, "-e", script, str(ROOT / "optiscout" / "static" / "app.js")],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "OK")

    def test_r2_rework_s1_m1_m2_m3_m4_l1_l2(self):
        # 逐项覆盖第 2 轮复审全部 7 处收口点（R2-S1、R2-M1..M4、R2-L1..L2）
        r2_proj = self.work / "r2_project"
        shutil.copytree(FIX / "sample_project", r2_proj)
        cfg_file = self.work / "r2_cfg.json"
        save(cfg_file, **self.cfg)
        base_run = self.records / "2026-12-17_053000_r2_base"
        res = run_pipeline(
            RunOptions(target=str(r2_proj), run_dir=str(base_run), offline=True, config=str(cfg_file)),
            self.cfg,
        )
        self.assertTrue(res["ok"])
        p_doc = create_plan(base_run, only="C02", cfg=self.cfg)
        pid = p_doc["id"]
        approve_plan(base_run, pid)

        # R2-S1: 目标 .git stat 抛出 PermissionError 时，带/不带 stamp 的 /api/run 均绝不返 500
        _, _, raw_st = self._get(f"/api/run?id={urllib.parse.quote(base_run.name)}")
        old_stamp = json.loads(raw_st)["stamp"]
        orig_stat = Path.stat
        git_path = r2_proj / ".git"
        def deny_git_stat(path_self, *args, **kwargs):
            if path_self == git_path:
                raise PermissionError("git stat denied")
            return orig_stat(path_self, *args, **kwargs)
        with patch.object(Path, "stat", deny_git_stat):
            c1, _, _ = self._get(f"/api/run?id={urllib.parse.quote(base_run.name)}")
            c2, _, _ = self._get(
                f"/api/run?id={urllib.parse.quote(base_run.name)}&stamp={urllib.parse.quote(old_stamp)}"
            )
        self.assertEqual(c1, 200)
        self.assertEqual(c2, 200)

        # R2-M1: (a) 账本缺 schema_version -> approve/reject 全禁
        no_ver_ledger = self.records / "2026-12-17_053010_r2_m1_ledger"
        shutil.copytree(base_run, no_ver_ledger)
        ld = json.loads((no_ver_ledger / "plan_approvals.json").read_text("utf-8"))
        ld.pop("schema_version", None)
        (no_ver_ledger / "plan_approvals.json").write_text(json.dumps(ld), encoding="utf-8")
        _, _, raw_l = self._get(f"/api/run?id={urllib.parse.quote(no_ver_ledger.name)}")
        pl_l = json.loads(raw_l)["plans"][0]
        self.assertEqual(pl_l["status"], "stale")
        self.assertFalse(pl_l["can_approve"])
        self.assertFalse(pl_l["can_reject"])

        # R2-M1: (b) 计划 schema_version=2 -> approve/reject 全禁
        bad_ver_plan = self.records / "2026-12-17_053020_r2_m1_ver2"
        shutil.copytree(base_run, bad_ver_plan)
        pfile = bad_ver_plan / "plans" / f"{pid}.json"
        pd = json.loads(pfile.read_text("utf-8"))
        pd["schema_version"] = 2
        pfile.write_text(json.dumps(pd), encoding="utf-8")
        _, _, raw_v2 = self._get(f"/api/run?id={urllib.parse.quote(bad_ver_plan.name)}")
        pl_v2 = json.loads(raw_v2)["plans"][0]
        self.assertEqual(pl_v2["status"], "stale")
        self.assertFalse(pl_v2["can_approve"])
        self.assertFalse(pl_v2["can_reject"])

        # R2-M1: (c) 计划缺 patrol_change_id 必填键 -> 禁 approve
        no_pcid = self.records / "2026-12-17_053030_r2_m1_nopcid"
        shutil.copytree(base_run, no_pcid)
        pfile2 = no_pcid / "plans" / f"{pid}.json"
        pd2 = json.loads(pfile2.read_text("utf-8"))
        pd2.pop("patrol_change_id", None)
        pfile2.write_text(json.dumps(pd2), encoding="utf-8")
        _, _, raw_np = self._get(f"/api/run?id={urllib.parse.quote(no_pcid.name)}")
        self.assertFalse(json.loads(raw_np)["plans"][0]["can_approve"])

        # R2-M1: (d) 目标 main.py 无读权限 -> 禁 approve；(e) 任务书 .md 无读权限 -> approve/reject 全禁
        orig_open = Path.open
        target_main = (r2_proj / "main.py").resolve()
        def deny_main_open(path_self, *args, **kwargs):
            if path_self.resolve() == target_main:
                raise PermissionError("main.py denied")
            return orig_open(path_self, *args, **kwargs)
        with patch.object(Path, "open", deny_main_open):
            _, _, raw_dm = self._get(f"/api/run?id={urllib.parse.quote(base_run.name)}")
        self.assertFalse(json.loads(raw_dm)["plans"][0]["can_approve"])

        plan_md = (base_run / p_doc["md_file"]).resolve()
        def deny_md_open(path_self, *args, **kwargs):
            if path_self.resolve() == plan_md:
                raise PermissionError("md denied")
            return orig_open(path_self, *args, **kwargs)
        with patch.object(Path, "open", deny_md_open):
            _, _, raw_dmd = self._get(f"/api/run?id={urllib.parse.quote(base_run.name)}")
        pl_dmd = json.loads(raw_dmd)["plans"][0]
        self.assertEqual(pl_dmd["status"], "stale")
        self.assertFalse(pl_dmd["can_approve"])
        self.assertFalse(pl_dmd["can_reject"])

        # R2-M2 + R2-M3: 巡逻来源严格校验（缺 decision / 缺 state.status / card.refs=null）+ 坏结构 patrol.json（{}/字符串 changes）+ done/incomplete 矛盾态
        p_dir = self.records / "2026-12-17_053100_r2_patrol_edges"
        run_patrol(RunOptions(command="patrol", target=str(r2_proj), run_dir=str(p_dir), offline=True, config=str(cfg_file)), self.cfg)
        # (a) 变化缺 decision、card.refs=null -> next_cmd 必须为空
        save(
            p_dir / "patrol.json",
            baseline_run=str(p_dir),
            is_initial_baseline=False,
            incomplete=False,
            summary="测试来源校验",
            changes=[
                {
                    "id": "P01", "status": "verified", "change_type": "new_version",
                    "candidate_id": "C01", "candidate_key": "k1", "ref_uid": "local",
                    "title": "缺 decision", "summary": "s",
                    "candidate": {"id": "C01", "stable_key": "k1", "status": "verified"},
                    "card": {"id": "C01", "status": "verified", "refs": []},
                },
                {
                    "id": "P02", "status": "verified", "decision": "act", "change_type": "new_version",
                    "candidate_id": "C02", "candidate_key": "k2", "ref_uid": "local",
                    "title": "card.refs 为 null", "summary": "s",
                    "candidate": {"id": "C02", "stable_key": "k2", "status": "verified"},
                    "card": {"id": "C02", "status": "verified", "refs": None},
                },
            ],
        )
        _, _, raw_m2 = self._get(f"/api/run?id={urllib.parse.quote(p_dir.name)}")
        chs_m2 = json.loads(raw_m2)["patrol"]["changes"]
        self.assertEqual(chs_m2[0]["next_cmd"], "")
        self.assertEqual(chs_m2[1]["next_cmd"], "")

        # (b) state.status 缺失但 stages.patrol.status=done -> 不给 plan/dismiss
        p_nost = self.records / "2026-12-17_053110_r2_m2_nostatus"
        shutil.copytree(p_dir, p_nost)
        st_no = json.loads((p_nost / "state.json").read_text("utf-8"))
        st_no.pop("status", None)
        (p_nost / "state.json").write_text(json.dumps(st_no), encoding="utf-8")
        save(
            p_nost / "patrol.json",
            baseline_run=str(p_nost), is_initial_baseline=False, incomplete=False, summary="s",
            changes=[{
                "id": "P01", "status": "verified", "decision": "act", "change_type": "new_version",
                "candidate_id": "C01", "candidate_key": "k1", "ref_uid": "local",
                "title": "t", "summary": "s",
                "candidate": {"id": "C01", "stable_key": "k1", "status": "verified"},
                "card": {"id": "C01", "status": "verified", "refs": []},
            }],
        )
        _, _, raw_ns = self._get(f"/api/run?id={urllib.parse.quote(p_nost.name)}")
        self.assertEqual(json.loads(raw_ns)["patrol"]["changes"][0]["next_cmd"], "")
        self.assertEqual(json.loads(raw_ns)["patrol"]["changes"][0]["dismiss_cmd"], "")

        # (c) R2-M3: patrol.json={} 或 changes="bad" 必须归 corrupt，绝不判 done
        for label, payload in (("empty", {}), ("bad_changes", {"schema_version": 1, "incomplete": False, "changes": "bad", "summary": ""})):
            p_bad = self.records / f"2026-12-17_053120_r2_m3_{label}"
            shutil.copytree(p_dir, p_bad)
            (p_bad / "patrol.json").write_text(json.dumps(payload), encoding="utf-8")
            _, _, raw_b = self._get(f"/api/run?id={urllib.parse.quote(p_bad.name)}")
            self.assertEqual(json.loads(raw_b)["patrol"]["patrol_state"], "corrupt", label)

        # (d) R2-M3: state.status="done" 与 patrol.json.incomplete=True 矛盾态 -> corrupt 且 resume_cmd 为空
        p_contra = self.records / "2026-12-17_053130_r2_m3_contra"
        shutil.copytree(p_dir, p_contra)
        save(p_contra / "patrol.json", baseline_run=str(p_contra), is_initial_baseline=False, incomplete=True, summary="未完", changes=[])
        _, _, raw_ct = self._get(f"/api/run?id={urllib.parse.quote(p_contra.name)}")
        v_ct = json.loads(raw_ct)
        self.assertEqual(v_ct["patrol"]["patrol_state"], "corrupt")
        self.assertEqual(v_ct["resume_cmd"], "")

        # R2-M4: 复制运行目录后，展示层报告 markdown 与 rejected 同步指向新目录/清空旧命令，且不改磁盘原文件
        copied_rep = self.records / "2026-12-17_053200_r2_m4_copied"
        shutil.copytree(base_run, copied_rep)
        orig_disk_md = (copied_rep / "report.md").read_text("utf-8")
        _, _, raw_m4 = self._get(f"/api/run?id={urllib.parse.quote(copied_rep.name)}")
        rep_m4 = json.loads(raw_m4)["report"]
        self.assertIn(str(copied_rep), rep_m4["markdown"])
        self.assertNotIn(str(base_run), rep_m4["markdown"])
        for rej in rep_m4.get("rejected", []):
            self.assertEqual(rej.get("next_cmd", ""), "")
        self.assertEqual((copied_rep / "report.md").read_text("utf-8"), orig_disk_md)

        # R2-L1: 超过 50 个目标文件（55 个）时修改第 55 个文件，带旧 stamp 仍能即时感知变化（不返 unchanged=true）
        many_proj = self.work / "many_files_proj"
        shutil.copytree(FIX / "sample_project", many_proj)
        extra_files = []
        for idx in range(55):
            fn = f"mod_{idx:02}.py"
            (many_proj / fn).write_text(f"X = {idx}\n", encoding="utf-8")
            extra_files.append(fn)
        many_run = self.records / "2026-12-17_053300_r2_l1_many"
        many_cfg = json.loads(json.dumps(self.cfg))
        many_cfg["backends"]["fake"]["script"]["planner"]["files"] = ["main.py"] + extra_files
        many_cfg["backends"]["fake"]["script"]["planner"]["allowed_scope"] = ["main.py"] + extra_files
        run_pipeline(RunOptions(target=str(many_proj), run_dir=str(many_run), offline=True, config=str(cfg_file)), many_cfg)
        mp = create_plan(many_run, only="C02", cfg=many_cfg)
        approve_plan(many_run, mp["id"])
        _, _, raw_m1 = self._get(f"/api/run?id={urllib.parse.quote(many_run.name)}")
        st_m1 = json.loads(raw_m1)["stamp"]
        (many_proj / extra_files[-1]).write_text("X = 9999\n", encoding="utf-8")
        _, _, raw_m2_l1 = self._get(
            f"/api/run?id={urllib.parse.quote(many_run.name)}&stamp={urllib.parse.quote(st_m1)}"
        )
        v_l1 = json.loads(raw_m2_l1)
        self.assertNotIn("unchanged", v_l1)
        self.assertEqual(v_l1["plans"][0]["status"], "stale")

        # R2-L2: partial 横幅动态 error.message 中的“无变化 / no changes”被后端+前端双层净化
        p_err = self.records / "2026-12-17_053400_r2_l2_err"
        shutil.copytree(p_dir, p_err)
        st_e = read(p_err / "state.json")
        st_e.pop("schema_version", None)
        st_e["status"] = "partial"
        st_e["incomplete"] = True
        st_e["error"] = {"type": "BudgetExceeded", "message": "局部无变化 / no changes"}
        save(p_err / "state.json", **st_e)
        _, _, raw_l2 = self._get(f"/api/run?id={urllib.parse.quote(p_err.name)}")
        v_l2 = json.loads(raw_l2)
        self.assertNotIn("无变化", v_l2["error"]["message"])
        self.assertNotIn("no changes", v_l2["error"]["message"].lower())

    def test_no_private_project_import(self):
        for rel in ("optiscout/autoconfig.py", "optiscout/webui.py", "optiscout/cli.py", "optiscout_ui.pyw"):
            text = (ROOT / rel).read_text("utf-8")
            self.assertNotIn("import legacy_project", text, rel)
            self.assertNotIn("from legacy_project", text, rel)
