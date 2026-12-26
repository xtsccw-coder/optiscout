"""桌面操作界面、代码热场和它们依赖的接口。"""
import http.client
import json
import re
import shutil
import subprocess
import sys
import threading
import unittest
import urllib.parse
from unittest.mock import patch

from optiscout.common import ROOT, config, read, save
from optiscout.desktop_api import DesktopApi, git_preview, new_token, provider_view
from optiscout.folder_fix import diff_rows
from optiscout.scan import analyst_profile, outline, profile, _line_shape
from optiscout.webui import STATIC_FILES, PanelServer, run_view
from optiscout.winutil import find_codex, listening
from test_core import FIX, LocalCase
import test_desktop_v2
from test_frontend1 import NODE_HARNESS

STATIC = ROOT / "optiscout/static"

# 在面板测试环境里加上窗口外壳：令牌、消息通道，以及离线的接口应答。
SHELL = r"""
sandbox.window.optiscoutDesktop = true;
if (payload.token) sandbox.window.optiscoutSession = payload.token;
sandbox.window.chrome = { webview: { postMessage() {}, addEventListener() {} } };
sandbox.document.documentElement.classList = { add() {} };
for (const id of ["dock", "marks", "desktopDialog", "desktopNew", "desktopModels", "app"]) elements["#" + id] = makeEl(id);
const query = sandbox.document.querySelector;
sandbox.document.querySelector = (s) => (s === "[data-desk-home]" ? null : query(s));
vm.runInNewContext(fs.readFileSync(payload.deskJs, "utf8"), sandbox);
"""


def render(view, *, token="t" * 43, desktop=True, tab="actions"):
    code = NODE_HARNESS
    marker = "vm.runInNewContext(code, sandbox"
    assert code.count(marker) == 1
    if desktop:
        code = code.replace(marker, SHELL + marker)
    code = code.replace("    view: elements", "    dock: (elements['#dock'] || {}).innerHTML || '',\n"
                        "    marks: (elements['#marks'] || {}).innerHTML || '',\n"
                        "    leaked: 'optiscoutSession' in sandbox.window,\n    view: elements")
    proc = subprocess.run(["node", "-e", code], capture_output=True, timeout=20, check=False, input=json.dumps(
        dict(appJs=str(STATIC / "app.js"), deskJs=str(STATIC / "desktop.js"), view=view, tab=tab, lang="zh",
             token=token)).encode())
    if proc.returncode:
        raise AssertionError(proc.stderr.decode("utf8", "replace"))
    return json.loads(proc.stdout.decode("utf8"))


class DesktopApiForUi(test_desktop_v2.DesktopV2):
    """只复用准备数据的方法，不重复跑父类用例。"""

    def test_tampered_folder_preview_is_rejected(self):
        ids, _ = self.prepare()
        path = self.api.runs[ids["run_id"]]["folder"] / "improve" / ids["plan_id"] / "folder-result.json"
        data = read(path)
        data["diffs"][0]["diff"] = "unrelated text"
        save(path, **data)
        with self.assertRaisesRegex(ValueError, "预览"):
            self.api.result(ids["run_id"], ids["plan_id"])
        self.assertEqual(self.initial, self.file.read_bytes())

    def test_prepared_plan_gets_a_fresh_ticket(self):
        job = self.finish(self.post("jobs/analyze", target=str(self.target), allow_network=False))
        card = self.post("fixes/prepare", run_id=job["run_id"], candidate_id="C02")
        ids = dict(run_id=job["run_id"], plan_id=card["plan_id"])
        # 名称里的中文和符号按浏览器的方式编码，也要能找到。
        route = "/api/v2/fixes/{}/{}/result".format(*(urllib.parse.quote(x, safe="") for x in ids.values()))
        self.assertIn("%", route)
        fresh = self.api.dispatch("GET", route, {}, self.api.token)
        self.assertEqual(fresh["status"], "prepared")
        self.assertEqual(fresh["content_digest"], card["content_digest"])
        self.assertEqual(card["target"], str(self.target))
        self.assertIn("main.py", card["allowed_scope"])
        self.assertEqual(card["allow_delete"], [])
        self.assertNotEqual(fresh["confirm_token"], card["confirm_token"])
        self.finish(self.post("fixes/run", **ids, confirm_token=fresh["confirm_token"]))
        self.assertEqual(self.file.read_bytes(), self.initial)


for name in [n for n in dir(test_desktop_v2.DesktopV2) if n.startswith("test_")]:
    setattr(DesktopApiForUi, name, None)


@unittest.skipUnless(shutil.which("node"), "需要 node")
class DesktopUi(LocalCase):
    def view(self, **state):
        from optiscout.pipeline import run_pipeline, RunOptions
        folder = self.work / "history/run"
        run_pipeline(RunOptions(target=str(FIX / "sample_project"), run_dir=str(folder), offline=True), self.cfg)
        return dict(run_view(self.cfg, folder), **state)

    def test_one_suggestion_at_a_time(self):
        view = self.view()
        out = render(view)
        frames = re.findall(r'<article class="sg frame[^>]*>', out["view"])
        self.assertEqual(len(frames), 3)
        self.assertEqual(sum(" hidden" not in x for x in frames), 1)
        self.assertEqual(out["marks"].count('class="mark '), 3)
        self.assertIn("<b>1</b> / 3", out["dock"])
        self.assertFalse(out["leaked"], "令牌不能留在 window 上")

    def test_old_run_offers_recheck_not_fix(self):
        out = render(self.view(simulated=False))
        self.assertIn('data-act="d-recheck"', out["dock"])
        self.assertNotIn('data-act="d-fix"', out["dock"])
        self.assertNotIn('data-act="copy"', out["view"])

    def test_plain_browser_stays_read_only(self):
        view = self.view(simulated=False)
        for options in (dict(desktop=False), dict(token="")):
            out = render(view, **options)
            self.assertNotIn('data-act="d-', "".join(str(x) for x in out.values()))
            self.assertIn("复制方案命令", out["view"])

    def test_cancelled_run_is_labelled(self):
        out = render(self.view(status="cancelled", report=None), desktop=False)
        self.assertIn("已停止", out["head"])
        self.assertIn("检查已停止", out["banner"])
        self.assertNotIn("st_cancelled", out["head"])


class DesktopReview(LocalCase):
    def test_diff_keeps_final_lines_separate(self):
        diff = diff_rows({"main.py": "a = 1"}, {"main.py": "a = 2"})[0]
        self.assertIn("-a = 1\n", diff["diff"])
        self.assertIn("\n+a = 2\n", diff["diff"])
        self.assertEqual((diff["added"], diff["deleted"]), (1, 1))

    def test_git_uses_verified_filenames_and_counts_code_not_headers(self):
        raw = 'diff --git "a/\\123" "b/\\123"\n--- a/x\n+++ b/x\n@@ -1 +1 @@\n---i\n+++i\n'
        row, = git_preview(raw, ["中文 名.py"])
        self.assertEqual(row["file"], "中文 名.py")
        self.assertEqual((row["added"], row["deleted"]), (1, 1))

    def test_missing_key_is_not_a_ready_remote(self):
        options = self.cfg["backends"]["openai_compat"]
        options.update(model="demo", base_url="https://test.invalid/v1")
        with patch("pathlib.Path.home", return_value=self.work):
            def row():
                return next(p for p in provider_view(self.cfg, {})["providers"] if p["name"] == "openai_compat")
            self.assertFalse(row()["configured"])
            self.assertEqual(row()["base_url"], options["base_url"])
            options["base_url"] = "http://127.0.0.1:1234/v1"
            self.assertTrue(row()["configured"])

    @patch("optiscout.desktop_api.detect_environment", return_value={})
    def test_magpie_existing_address_survives_role_only_save(self, _detect):
        api = DesktopApi(self.cfg, config_path=self.work / "config.json")
        self.addCleanup(api.close)
        options = dict(base_url="http://127.0.0.1:2345", model="demo/model")
        api.provider(dict(name="magpie", settings=options), save_config=True)
        view = api.provider(dict(name="magpie", roles={"reviewer": "magpie"}), save_config=True)
        self.assertEqual(view["roles"]["reviewer"], "magpie")
        self.assertEqual(next(p for p in view["providers"] if p["name"] == "magpie")["base_url"], options["base_url"])
        self.assertTrue(api.provider(dict(name="magpie"), save_config=False)["ok"])

    def test_first_run_shows_the_roles_the_job_will_use(self):
        detected = {"claude": {"available": True, "exe": "claude"},
                    "gemini": {"available": True, "exe": "gemini"}}
        api = DesktopApi(config(ROOT / "config.default.json"), config_path=self.work / "local.json")
        self.addCleanup(api.close)
        with patch("optiscout.desktop_api.detect_environment", return_value=detected):
            view = api.dispatch("GET", "/api/v2/providers", {}, api.token)
            self.assertEqual(view["roles"], dict(scout_analyst="claude", fixer="claude", reviewer="gemini"))
            self.assertEqual(api.cfg["roles"]["analyst"], "claude")
            self.assertFalse(api.config_path.exists())
            saved = api.provider(dict(name="claude", roles={"reviewer": "claude"}), save_config=True)
            self.assertEqual(set(saved["roles"].values()), {"claude"})

    def test_cancel_is_not_queued_behind_model_work(self):
        from unittest.mock import Mock
        api = DesktopApi(self.cfg, config_path=self.work / "config.json")
        job_id = "1" * 32
        job = api.jobs[job_id] = Mock()
        job.cancel.return_value = {"status": "cancelled"}
        with api.lock:
            worker = threading.Thread(target=api.dispatch, args=(
                "POST", "/api/v2/jobs/" + job_id + "/cancel", {}, api.token))
            worker.start()
            worker.join(2)
            self.assertFalse(worker.is_alive())
            job.cancel.assert_called_once()


class HeatField(LocalCase):
    @unittest.skipUnless(shutil.which("node"), "需要 Node.js 运行画布测试")
    def test_heat_positions_and_canvas_reuse(self):
        result = subprocess.run(["node", str(ROOT / "tests/heat_field.cjs")], capture_output=True,
                                text=True, encoding="utf8", timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "HEAT_OK")

    def test_outline_has_shape_but_no_source(self):
        root = self.work / "demo"
        root.mkdir()
        (root / "a.py").write_text("def secret_name():\n    return 'private text'\n\n", encoding="utf8")
        p, _ = profile(root, self.cfg)
        path, lines, shape = p["outline"]["files"][0]
        self.assertEqual((path, lines, len(shape)), ("a.py", 3, 3))
        self.assertEqual(shape[2], "#")
        self.assertNotIn("private", json.dumps(p["outline"]))
        self.assertNotIn("outline", analyst_profile(p))

    def test_outline_is_bounded(self):
        rows = bytes([_line_shape("    x = 1")]) * 100000
        data = outline([("big.py", rows), ("empty.py", b"")])
        self.assertLessEqual(sum(len(f[2]) for f in data["files"]), 24002)
        self.assertEqual(data["files"][0][1], 100000)
        self.assertTrue(all(0 <= _line_shape(x) < 90 for x in ("", "\t" * 40 + "x" * 999, "x")))


class Shipping(LocalCase):
    def test_every_page_asset_is_served_and_packaged(self):
        page = (STATIC / "index.html").read_text("utf8")
        used = set(re.findall(r'/static/([\w.]+)', page))
        self.assertLessEqual(used, set(STATIC_FILES))
        sys.path.insert(0, str(ROOT / "tools"))
        self.addCleanup(sys.path.remove, str(ROOT / "tools"))
        import build_windows
        self.assertLessEqual({"optiscout/static/" + n for n in STATIC_FILES}, set(build_windows.FILES))

    def test_static_files_over_http(self):
        with PanelServer(("127.0.0.1", 0), self.cfg, desktop_token=new_token()) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                for name in ("heat.js", "desktop.js"):
                    conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
                    conn.request("GET", "/static/" + name)
                    resp = conn.getresponse()
                    self.assertEqual((resp.status, resp.getheader("Content-Type").split(";")[0]),
                                     (200, "text/javascript"))
                    resp.read()
                    conn.close()
            finally:
                server.shutdown()
                thread.join()

    @unittest.skipUnless(sys.platform == "win32", "只在 Windows 上探测")
    def test_missing_system_tools_do_not_break_model_list(self):
        with patch("optiscout.winutil.shutil.which", return_value=None), \
                patch("optiscout.winutil.Path.glob", return_value=[]), \
                patch("optiscout.winutil.run_process", side_effect=FileNotFoundError):
            self.assertEqual(find_codex(), "")
            self.assertFalse(listening("127.0.0.1", 1))
