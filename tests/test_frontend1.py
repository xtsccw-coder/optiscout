"""前端第一轮（方案卡片与改进结果懒人化展示 + Markdown 反斜杠转义）接口与渲染回归测试。"""
import http.client
import json
import os
import shutil
import subprocess
import threading
import unittest
import urllib.parse
from pathlib import Path
from unittest.mock import patch

from optiscout import differential
from optiscout.common import ROOT, read, save
from optiscout.improve import adopt, discard
from optiscout.plan import reject_plan
from optiscout.records import load_run_state, improvements
from optiscout.webui import PanelServer, read_text, run_view
from test_improve import ImproveCase

APP_JS = ROOT / "optiscout" / "static" / "app.js"

NODE_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");

const payload = JSON.parse(fs.readFileSync(0, "utf8"));
const code = fs.readFileSync(payload.appJs, "utf8");

function makeEl(id = "") {
  return {
    id,
    innerHTML: "",
    textContent: "",
    hidden: false,
    dataset: {},
    value: "",
    title: "",
    placeholder: "",
    style: {},
    scrollTop: 0,
    offsetTop: 0,
    classList: { toggle() {}, add() {}, remove() {}, contains() { return false; } },
    setAttribute() {},
    addEventListener() {},
    focus() {},
    contains() { return false; },
    querySelector() { return makeEl(); },
    querySelectorAll() { return []; },
  };
}

const elements = {};
for (const id of [
  "head", "stepper", "banner", "tabs", "view", "rail", "runs", "projFilter",
  "runSel", "q", "conn", "toast", "scrim", "drawer", "drawerHead", "drawerTabs", "drawerBody",
  "scroller", "sidebar", "sideScrim",
]) {
  elements["#" + id] = makeEl(id);
}

const storage = { "os.lang": payload.lang || "zh", "os.theme": payload.theme || "dark" };
const sandbox = {
  console,
  URL,
  URLSearchParams,
  AbortController,
  setTimeout: () => 0,
  clearTimeout: () => {},
  setInterval: () => 0,
  clearInterval: () => {},
  encodeURIComponent,
  decodeURIComponent,
  localStorage: {
    getItem: (k) => (k in storage ? storage[k] : null),
    setItem: (k, v) => { storage[k] = String(v); },
  },
  navigator: { language: payload.lang === "en" ? "en-US" : "zh-CN", clipboard: { writeText: async () => {} } },
  location: { hash: `#run=${encodeURIComponent(payload.view.id)}&tab=${encodeURIComponent(payload.tab)}` },
  history: { replaceState() {} },
  window: { addEventListener() {} },
  document: {
    title: "",
    documentElement: { dataset: {}, lang: "" },
    querySelector: (s) => elements[s] || makeEl(s),
    querySelectorAll: () => [],
    addEventListener() {},
  },
  fetch: async (url) => {
    let data = {};
    if (url.startsWith("/api/runs")) {
      data = {
        runs: [{
          id: payload.view.id,
          project_key: payload.view.project_key || "demo",
          project_name: payload.view.project_name || "demo",
          target: payload.view.target || "",
          created: payload.view.created || "",
          status: payload.view.status || "done",
          kind: payload.view.kind || "run",
          plans_count: (payload.view.plans || []).length,
        }],
        projects: [],
      };
    } else if (url.startsWith("/api/run")) {
      data = payload.view;
    }
    return { ok: true, status: 200, json: async () => data };
  },
};
sandbox.globalThis = sandbox;

vm.runInNewContext(code, sandbox, { filename: payload.appJs });

(async () => {
  for (let i = 0; i < 12; i++) {
    await new Promise((r) => setImmediate(r));
  }
  process.stdout.write(JSON.stringify({
    head: elements["#head"].innerHTML,
    stepper: elements["#stepper"].innerHTML,
    tabs: elements["#tabs"].innerHTML,
    banner: elements["#banner"].innerHTML,
    view: elements["#view"].innerHTML,
  }));
})().catch((err) => {
  process.stderr.write(String(err && err.stack ? err.stack : err));
  process.exit(1);
});
"""


def _render_in_node(view: dict, *, tab: str = "plans", lang: str = "zh") -> dict:
    proc = subprocess.run(
        ["node", "-e", NODE_HARNESS],
        input=json.dumps({"appJs": str(APP_JS), "view": view, "tab": tab, "lang": lang}).encode("utf-8"),
        capture_output=True,
        timeout=20,
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(f"node harness failed: {proc.stderr.decode('utf-8', 'replace')}")
    return json.loads(proc.stdout.decode("utf-8"))


class Frontend1Tests(ImproveCase):
    def _start_panel(self):
        srv = PanelServer(("127.0.0.1", 0), self.cfg)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        return srv, port

    def _get(self, port: int, path: str):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            conn.request("GET", path, headers={"Host": f"127.0.0.1:{port}"})
            resp = conn.getresponse()
            return resp.status, resp.read().decode("utf-8", "replace")
        finally:
            conn.close()

    @unittest.skipUnless(shutil.which("node"), "需要本机 node 校验面板")
    def test_pending_patrol_banner(self):
        view = run_view(self.cfg, self.folder)
        view["patrol"].update(available=True, patrol_state="done", pending_count=3)
        self.assertIn("3 条建议尚未提醒", _render_in_node(view, tab="patrol")["view"])
        view["patrol"]["pending_count"] = 0
        self.assertNotIn("条建议尚未提醒", _render_in_node(view, tab="patrol")["view"])

    @unittest.skipUnless(shutil.which("node"), "需要本机 node 校验面板")
    def test_dependency_delta_is_visible_in_patrol_card(self):
        view = run_view(self.cfg, self.folder)
        view["patrol"].update(
            available=True, patrol_state="done", incomplete=False,
            changes=[dict(id="P01", decision="act", change_type="dependency_changed",
                          title="依赖发生变化", summary="锁定版本发生变化",
                          dependency_delta=dict(updated=1, added=0, removed=0, items=[
                              dict(file="package-lock.json", before="a 1.0.0", after="a 2.0.0")
                          ]), next_cmd="optiscout plan x", dismiss_cmd="optiscout dismiss x")],
        )
        rendered = _render_in_node(view, tab="patrol")
        self.assertIn("依赖记录：变更 1", rendered["view"])
        self.assertIn("package-lock.json", rendered["view"])
        self.assertIn("a 1.0.0", rendered["view"])
        self.assertIn("a 2.0.0", rendered["view"])
        delta = view["patrol"]["changes"][0]["dependency_delta"]
        delta.update(omitted=7, uncompared_locks=2)
        delta["items"][0].update(group="lock", file="<script>alert(1)</script>")
        view["patrol"].update(changes=[], project_changes=dict(deps_changed=True, dependency_delta=delta))
        html = _render_in_node(view, tab="patrol", lang="en")["view"]
        self.assertIn("2 lockfiles not compared", html)
        self.assertIn("Locked version", html)
        self.assertIn("7 more not shown", html)
        self.assertNotIn("<script>alert", html)
        self.assertIn("&lt;script&gt;", html)
        delta["items"] = [dict(group="go_sum", file="go.sum", after="example.org/lib v1.0.0")]
        go_zh = _render_in_node(view, tab="patrol")["view"]
        self.assertIn("Go 校验记录", go_zh)
        self.assertIn("新增校验记录", go_zh)
        self.assertNotIn("→", go_zh)
        self.assertIn("Go checksum entry", _render_in_node(view, tab="patrol", lang="en")["view"])
        delta["items"] = "damaged"
        self.assertNotIn("dep-row", _render_in_node(view, tab="patrol")["view"])

    @unittest.skipUnless(shutil.which("node"), "需要本机 node 校验面板")
    def test_missing_comparison_is_visible_before_approval(self):
        self.create(approve=False, comparison_reason="依赖全局缓存")
        html = _render_in_node(run_view(self.cfg, self.folder))["view"]
        self.assertIn("未做原版对照", html)
        self.assertIn("依赖全局缓存", html)
        self.assertNotIn("看输入", html)

    @unittest.skipUnless(shutil.which("node"), "需要本机 node 校验面板")
    def test_comparison_display_and_reverted_baseline(self):
        self.create(approve=False, python_compare=dict(module="main", function="unique",
                                                       inputs=[[[3, 2, 3]], [[]]]))
        view = run_view(self.cfg, self.folder)
        pending = _render_in_node(view)["view"]
        self.assertIn("查看输入", pending)
        self.assertIn("原版对照", pending)
        self.assertIn("列表最长 4097 项", pending)
        self.assertIn("不能据此认定提速", pending)
        view["improvements"] = [dict(status="failed", plan_id=self.pid, summary="原版对照发现差异",
                                     verification="已回退，仅原版通过验证", rounds=[
                                         dict(round=0, kept=True, comparison=dict(status="baseline", count=10, exceptions=3,
                                             max_lengths={"list": 4097, "str": 8}, normal_max_lengths={"list": 3, "str": 0})),
                                         dict(round=1, kept=False, reason="第 2 组发现差异")])]
        html = _render_in_node(view)["view"]
        self.assertIn("仅原版通过验证", html)
        self.assertIn("3 组异常", html)
        self.assertIn("正常返回的列表输入最长 3 项", html)
        self.assertIn("正常返回的文本输入最长 0 个字符", html)
        self.assertIn("Longest successful input: 3 list items", _render_in_node(view, lang="en")["view"])
        self.assertIn("未送审", html)
        self.assertIn("第 2 组发现差异", html)
        self.assertNotIn("复制合并命令", html)
        self.assertNotIn("optiscout adopt", html)

    def test_failed_log_links_only_to_existing_check(self):
        self.create(verify_commands=['python -c "exit(1)"'])
        self.cfg["improve"]["max_rework"] = 0
        self.assertEqual(self.execute()["status"], "failed")
        view = run_view(self.cfg, self.folder)
        rel = f"improve/{self.pid}/check-001.txt"
        self.assertEqual(view["improvements"][0]["failed_log"], rel)
        if shutil.which("node"):
            html = _render_in_node(view)["view"]
            self.assertIn("查看失败日志", html)
            self.assertIn(f'data-path="{rel}"', html)
        path = self.wt.parent / "evidence.json"
        record = read(path)
        record["checks"][0]["output"] = "../../log.txt"
        save(path, **record)
        self.assertIsNone(run_view(self.cfg, self.folder)["improvements"][0]["failed_log"])

    def test_outdated_comparison_never_offers_resume_or_adoption(self):
        self.create(python_compare=dict(module="main", function="unique", inputs=[[[3, 2, 3]], [[]]]))
        self.edits = [{"main.py": "def unique(values):\n    return list(dict.fromkeys(values))\n"}]
        for stage, command in (("partial", "resume_cmd"), ("done", "adopt_cmd")):
            result = self.execute(max_calls=0) if stage == "partial" else self.execute()
            self.assertEqual(result["status"], stage, result["summary"])
            self.assertTrue(result[command])
            evidence = self.wt.parent / "evidence.json"
            previous = evidence.read_bytes()
            with patch.object(differential, "VERSION", "future"):
                bundle = load_run_state(self.folder)
                view = run_view(self.cfg, self.folder)
                self.assertEqual(view["plans"][0]["status"], "stale")
                direct = improvements(self.folder)[0]
                self.assertFalse(direct["resume_cmd"])
                self.assertFalse(direct["adopt_cmd"])
                self.assertIn("重新定方案", direct["action_blocked"])
                for data in (bundle, bundle["report"], view, view["report"]):
                    row = data["improvements"][0]
                    self.assertFalse(row["resume_cmd"])
                    self.assertFalse(row["adopt_cmd"])
                    self.assertTrue(row["discard_cmd"])
                    self.assertIn("重新定方案", row["action_blocked"])
                self.assertNotIn("optiscout adopt ", view["report"]["markdown"])
                self.assertNotIn("optiscout improve ", view["report"]["markdown"])
                self.assertTrue(view["improvements"][0]["evidence_file"])
                if shutil.which("node"):
                    rendered = _render_in_node(view)
                    self.assertNotIn("去验收", rendered["banner"])
                    self.assertNotIn("复制合并命令", rendered["view"])
                    self.assertNotIn("optiscout adopt", rendered["view"])
                    self.assertNotIn("复制续跑命令", rendered["view"])
                    self.assertIn("重新定方案", rendered["view"])
                    self.assertIn("复制放弃命令", rendered["view"])
                with self.assertRaisesRegex(ValueError, "重新定方案") as error:
                    self.execute()
                self.assertNotIn("optiscout approve", str(error.exception))
            self.assertEqual(evidence.read_bytes(), previous)
            self.assertTrue(run_view(self.cfg, self.folder)["improvements"][0][command])
        reject_plan(self.folder, self.pid, "先暂停")
        view = run_view(self.cfg, self.folder)
        self.assertFalse(view["improvements"][0]["adopt_cmd"])
        self.assertIn("驳回", view["improvements"][0]["action_blocked"])

    def test_evidence_file_exposed_and_readable_before_and_after_cleanup(self):
        self.create(
            files=["main.py"],
            allowed_scope=["main.py"],
            verify_commands=['python -c "print(1)"'],
            command_notes={"verify_commands": ["确认主程序基础检查通过"]},
        )
        self.script["reviewer"] = {
            "verdict": "pass",
            "issues": [{"severity": "low", "message": "上线前请确认日志输出"}],
        }
        self.execute()

        view_done = run_view(self.cfg, self.folder)
        imp_done = view_done["improvements"][0]
        expected_rel = f"improve/{self.pid}/evidence.md"
        self.assertEqual(imp_done["evidence_file"], expected_rel)
        # 相对路径允许读取，绝对路径仍被安全检查拒绝
        doc_done = read_text(self.folder, expected_rel)
        self.assertIsNotNone(doc_done)
        self.assertIn(self.pid, doc_done["text"])
        self.assertIsNone(read_text(self.folder, imp_done["evidence_path"]))
        self.assertIsNone(read_text(self.folder, f"improve/{self.pid}/../../../secret.txt"))

        # 采纳并清理工作树后，evidence.md 保留且依然可通过 /api/file 读取
        adopt(self.folder, self.pid)
        discard(self.folder, self.pid)
        view_clean = run_view(self.cfg, self.folder)
        imp_clean = view_clean["improvements"][0]
        self.assertEqual(imp_clean["status"], "adopted")
        self.assertTrue(imp_clean["worktree_cleaned"])
        self.assertEqual(imp_clean["worktree"], "")
        self.assertEqual(imp_clean["evidence_file"], expected_rel)
        self.assertEqual(imp_clean["adopted_branch"], "main")

        srv, port = self._start_panel()
        try:
            rid = urllib.parse.quote(self.folder.name, safe="")
            rel_q = urllib.parse.quote(expected_rel, safe="")
            code, body = self._get(port, f"/api/file?id={rid}&path={rel_q}&tail=300000")
            self.assertEqual(code, 200, body)
            parsed = json.loads(body)
            self.assertEqual(parsed["path"], expected_rel)
            self.assertIn("工作树状态", parsed["text"])
            # 绝对路径走 /api/file 依然 404
            abs_q = urllib.parse.quote(imp_clean["evidence_path"], safe="")
            bad_code, _ = self._get(port, f"/api/file?id={rid}&path={abs_q}")
            self.assertEqual(bad_code, 404)
        finally:
            srv.shutdown()
            srv.server_close()

    @unittest.skipUnless(shutil.which("node"), "需要本机 node 校验前端渲染逻辑")
    def test_plans_tab_covers_all_lifecycle_states_and_requirements(self):
        # 1) 先跑完并采纳一份“已采纳并已清理”
        p_adopted_clean = self.create(
            title="已采纳并清理示例",
            files=["other.txt"],
            allowed_scope=["other.txt"],
            verify_commands=['python -c "print(1)"'],
            command_notes={"verify_commands": ["检查主入口输出"]},
        )
        self.edits = [{"other.txt": "adopted-clean\n"}]
        self.execute()
        adopt(self.folder, p_adopted_clean["id"])
        discard(self.folder, p_adopted_clean["id"])

        # 2) 再跑一份“已采纳未清理”
        p_adopted_dirty = self.create(
            title="已采纳待清理示例",
            files=["other.txt"],
            allowed_scope=["other.txt"],
            verify_commands=['python -c "print(2)"'],
            command_notes={"verify_commands": ["检查附属文件"]},
        )
        self.edits = [{"other.txt": "updated-for-adopt\n"}]
        self.execute()
        adopt(self.folder, p_adopted_dirty["id"])

        # 更新后续计划都在最新 HEAD 上创建
        # 3) 待审批（含目录范围警示、allow_delete、command_notes、metric）
        (self.target / "sub").mkdir(exist_ok=True)
        (self.target / "sub" / "mod.py").write_text("x = 1\n", encoding="utf-8")
        (self.target / "legacy.py").write_text("old = 1\n", encoding="utf-8")
        self.repo("add", "sub/mod.py", "legacy.py")
        self.base_commit()
        p_pending = self.create(
            approve=False,
            title="待审批带目录和删除权限",
            files=["sub/mod.py", "legacy.py"],
            allowed_scope=["sub/", "legacy.py"],
            allow_delete=["legacy.py"],
            metric=dict(
                command='python -c "print(open(\'score\', encoding=\'utf8\').read().strip())"',
                regex=r"([0-9.]+)",
                direction="min",
                min_delta=0.5,
                guards=['python -c "assert 1 == 1"'],
            ),
            verify_commands=['python -c "print(\'very-long-verify-command-keep-intact\')"'],
            command_notes={
                "metric": "读取当前耗时指标，越小越好",
                "guards": ["确认基础行为没有被改坏"],
                "verify_commands": ["跑一遍完整功能回归验证"],
            },
        )
        # 清理前面残留的 command_notes / allow_delete / metric 以便构造旧计划
        for k in ("command_notes", "allow_delete", "metric"):
            self.script["planner"].pop(k, None)

        # 4) 已批准未改进（旧计划无 command_notes，验证命令默认展开）
        p_approved = self.create(
            approve=True,
            title="已批准待启动旧计划",
            files=["main.py"],
            allowed_scope=["main.py"],
            verify_commands=['python -c "assert 2 > 1"'],
        )

        # 5) 改进完成、待验收（多轮指标 + 早停 + 审查多级别意见 + 4 条人工验收应截断到 3 条）
        self.cfg["improve"].update(max_rounds=6, stop_after=2, fork_after=2)
        p_done = self.create(
            approve=True,
            title="多轮指标早停待验收",
            files=["score", "main.py"],
            allowed_scope=["score", "main.py"],
            metric=dict(
                command='python -c "print(open(\'score\', encoding=\'utf8\').read().strip())"',
                regex=r"([0-9.]+)",
                direction="min",
                min_delta=1.0,
                guards=['python -c "assert float(open(\'score\').read()) >= 0"'],
            ),
            verify_commands=['python -c "assert float(open(\'score\').read()) < 5"'],
            command_notes={
                "metric": "测量核心得分",
                "guards": ["保证得分非负"],
                "verify_commands": ["确认得分已显著下降"],
            },
            manual_acceptance=["验收项一", "验收项二", "验收项三", "验收项四不应超过三条"],
        )
        self.edits = [
            {"score": "2.0", "main.py": "print('round1')\n"},
            {"score": "1.8", "main.py": "print('round2')\n"},
            {"score": "1.9", "main.py": "print('round3')\n"},
        ]
        self.script["reviewer"] = {
            "verdict": "pass",
            "issues": [
                {"severity": "medium", "message": "注意边界空输入处理"},
                {"severity": "low", "message": "建议补充注释"},
            ],
        }
        self.execute()

        # 6) 部分完成可续跑（--max-calls 0）
        for k in ("command_notes", "allow_delete", "metric"):
            self.script["planner"].pop(k, None)
        p_partial = self.create(
            approve=True,
            title="预算触顶可续跑",
            files=["main.py"],
            allowed_scope=["main.py"],
            verify_commands=['python -c "print(1)"'],
        )
        self.execute(max_calls=0)

        # 7) 改进失败（审查否决）
        p_failed = self.create(
            approve=True,
            title="审查否决导致失败",
            files=["main.py"],
            allowed_scope=["main.py"],
            verify_commands=['python -c "print(1)"'],
        )
        self.edits = [{"main.py": "print('rejected-by-reviewer')\n"}]
        self.script["reviewer"] = {
            "verdict": "reject",
            "issues": [{"severity": "high", "message": "引入了不兼容接口改动"}],
        }
        self.execute()

        # 8) 已驳回
        p_rejected = self.create(
            approve=False,
            title="人工驳回的方案",
            files=["main.py"],
            allowed_scope=["main.py"],
            verify_commands=['python -c "print(1)"'],
        )
        reject_plan(self.folder, p_rejected["id"], "本周期暂不调整")

        view = run_view(self.cfg, self.folder)
        # 核对接口字段
        by_id = {p["id"]: p for p in view["plans"]}
        self.assertTrue(by_id[p_approved["id"]]["improve_cmd"])
        self.assertEqual(by_id[p_pending["id"]]["allowed_scope"], ["sub/", "legacy.py"])
        self.assertEqual(by_id[p_pending["id"]]["allow_delete"], ["legacy.py"])
        self.assertEqual(by_id[p_pending["id"]]["command_notes"]["metric"], "读取当前耗时指标，越小越好")

        rendered = _render_in_node(view, tab="plans", lang="zh")
        html = rendered["view"]
        banner = rendered["banner"]

        # 顶部横幅：只算真正待审批的 1 份，绝不把已采纳（HEAD 漂移导致 raw plan stale）误报为待审批/失效
        self.assertIn("1 份方案待审批", banner)
        self.assertIn("去验收", banner)
        self.assertIn('title="4 份待处理"', rendered["tabs"])
        self.assertLess(html.index("复制合并命令"), html.index("复制续跑命令"))
        self.assertLess(html.index("复制续跑命令"), html.index(p_pending["id"]))
        self.assertIn("续跑命令已调高上限", html)
        self.assertNotIn('<p class="imp-summary">已快进合并', html)
        self.assertNotIn("份方案已失效", banner)

        # 2.1 流程条 5 步 + 终止态
        for step in ("待审批", "已批准", "改进中", "待验收", "已采纳", "已驳回", "改进失败"):
            self.assertIn(step, html)
        self.assertIn('aria-current="step"', html)

        # 2.2 下一步复制按钮语义与清晰说明
        self.assertIn("批准后，下面列出的检查命令可以在独立工作树中运行", html)
        self.assertIn("复制批准命令", html)
        self.assertIn("改进在独立工作树中进行，当前分支不受影响", html)
        self.assertIn("复制改进命令", html)
        self.assertIn("复制合并命令", html)
        self.assertIn("只做快进合并，不会推送。合并前当前工作区需要是干净的。", html)
        self.assertIn("复制放弃命令", html)
        self.assertIn("清理临时工作树，已合并的代码不受影响", html)
        self.assertIn("复制清理命令", html)
        self.assertIn("已合并到 main", html)
        self.assertNotIn("主分支", html)
        self.assertIn("复制续跑命令", html)

        # 2.3 允许修改范围目录警示 + allow_delete + 自动检查说明与完整命令 + 旧计划默认展开
        self.assertIn("整个目录", html)
        self.assertIn("允许删除", html)
        self.assertIn("检查命令（3 条）", html)
        self.assertIn("读取当前耗时指标，越小越好", html)
        self.assertIn("越小越好", html)
        self.assertIn("改善门槛 ≥ 0.5", html)
        self.assertIn("查看命令", html)
        self.assertIn("very-long-verify-command-keep-intact", html)
        self.assertIn('class="check-item expanded"', html)  # 旧计划默认展开

        # 2.4 改进结果区：改动行数、各轮结果表、第 0 轮基线、早停说明、审查中/低/高与否决、人工验收最多 3 条、查看证据、技术细节与原始数据
        self.assertIn("共 ", html)
        self.assertIn(" 行改动", html)
        self.assertIn("rounds-table", html)
        self.assertIn(">基线<", html)
        self.assertIn("提前结束：", html)
        self.assertIn("连续 2 轮没有进一步改善，已提前结束实验", html)
        self.assertIn(">通过<", html)
        self.assertIn(">否决<", html)
        self.assertIn(">高<", html)
        self.assertIn(">中<", html)
        self.assertIn(">低<", html)
        self.assertIn("<li>验收项一</li>", html)
        self.assertIn("<li>验收项三</li>", html)
        self.assertNotIn("<li>验收项四不应超过三条</li>", html)
        self.assertIn("查看证据", html)
        self.assertIn(f'data-path="improve/{p_adopted_clean["id"]}/evidence.md"', html)
        self.assertIn("技术细节", html)
        self.assertIn("原始数据", html)

        # 已采纳且已清理的卡片不应出现工作树路径，也不应出现“原批准已失效”红框
        clean_card_idx = html.index(p_adopted_clean["id"])
        next_card_idx = html.index("<article ", clean_card_idx + 1)
        clean_card = html[clean_card_idx:next_card_idx]
        self.assertNotIn("原批准已失效", clean_card)
        self.assertNotIn("optiscout approve", clean_card)
        self.assertNotIn("optiscout discard", clean_card)
        self.assertIn("已合并到 main", clean_card)
        self.assertIn("代码保留在 main", clean_card)
        self.assertIn("查看证据", clean_card)

        # 2.6 英文模式也能正常渲染且无报错
        rendered_en = _render_in_node(view, tab="plans", lang="en")
        self.assertIn("Copy merge command", rendered_en["view"])
        self.assertIn("View evidence", rendered_en["view"])
        self.assertIn("Raw data", rendered_en["view"])

    @unittest.skipUnless(shutil.which("node"), "需要本机 node 校验 Markdown 转义与 XSS")
    def test_markdown_backslash_escapes_table_pipes_and_xss(self):
        md_doc = "\n".join([
            r"普通转义：\_\_main\_\_、\*\*不是粗体\*\*、\[不是链接\](https://example.com)、\`不是代码\`、\\、\|、\~、\#",
            r"尖括号：\<script>alert(1)\</script> 以及 \> 不是引用",
            r"真实语法：**粗体**、`代码\_保留反斜杠`、\\`前面有反斜杠的代码`、[核实链接](<https://example.com/ok>)",
            "",
            r"| 名称 | 表达式 | 结尾反斜杠 |",
            r"|---|---|---|",
            r"| \_\_init\_\_ | a \| b | path\\| 末列 |",
            r"| \<tag\> | x \| y \| z | ok |",
        ])
        view = {
            "id": "md-test",
            "project_name": "md-test",
            "status": "done",
            "kind": "run",
            "plans": [{
                "id": "001-XSS",
                "title": '<img src=x onerror=alert(1)>',
                "status": "pending",
                "allowed_scope": ['<svg/onload=alert(2)>'],
                "allow_delete": ['<script>alert(3)</script>'],
                "files": ['main.py'],
                "refs": [],
                "verify_commands": ['echo "<img src=x onerror=alert(4)>"'],
                "command_notes": {"verify_commands": ['<b>说明XSS</b>']},
                "metric": {"command": 'echo 1', "direction": "max", "min_delta": 1, "guards": []},
                "manual_acceptance": ['<iframe src=x>'],
                "prohibitions": [],
                "stop_conditions": [],
                "approve_cmd": 'optiscout approve 001-XSS --run-dir "x"',
                "reject_cmd": 'optiscout reject 001-XSS "no" --run-dir "x"',
                "improve_cmd": "",
            }],
            "improvements": [{
                "plan_id": "001-XSS",
                "status": "done",
                "summary": '<script>evil()</script>',
                "scope": {"ok": True, "files": {'<img onerror=1>': "M"}, "lines": 3},
                "rounds": [{"round": 0, "metric": 1, "kept": True, "reason": "<script>r0</script>"}],
                "early_stop_reason": '<img src=x onerror=alert(9)>',
                "verification": "通过",
                "review": {"verdict": "pass", "issues": [{"severity": "high", "message": '<svg onload=alert(5)>'}]},
                "manual_acceptance": ['<script>m1</script>'],
                "evidence_file": "improve/001-XSS/evidence.md",
                "worktree_cleaned": False,
                "worktree": 'C:\\<script>wt</script>',
                "adopt_cmd": 'optiscout adopt "x" 001-XSS',
                "discard_cmd": 'optiscout discard "x" 001-XSS',
                "discard_label": "放弃并清理",
            }],
            "report": {
                "markdown": md_doc,
                "items": [{"id": "C01", "refs": [{"name": "ok", "url": "https://example.com/ok", "status": "verified", "link_safe": True}]}],
                "competitors": [],
            },
        }

        rep_html = _render_in_node(view, tab="report", lang="zh")["view"]
        # 2.5 反斜杠转义结果
        self.assertIn("__main__", rep_html)
        self.assertNotIn(r"\_\_main\_\_", rep_html)
        self.assertIn("**不是粗体**", rep_html)
        self.assertNotIn("<strong>不是粗体</strong>", rep_html)
        self.assertIn("[不是链接](https://example.com)", rep_html)
        self.assertNotIn("unverified-link", rep_html)
        self.assertIn("`不是代码`", rep_html)
        self.assertNotIn("<code>不是代码</code>", rep_html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", rep_html)
        self.assertNotIn("<script>", rep_html)
        self.assertIn("&gt; 不是引用", rep_html)
        self.assertNotIn("<blockquote>", rep_html)
        self.assertIn("<strong>粗体</strong>", rep_html)
        self.assertIn(r"<code>代码\_保留反斜杠</code>", rep_html)
        self.assertIn(r"\<code>前面有反斜杠的代码</code>", rep_html)
        self.assertIn('href="https://example.com/ok"', rep_html)

        # 表格 \| 不切分，\\| 正确切分
        self.assertIn("<td>__init__</td><td>a | b</td><td>path\\</td><td>末列</td>", rep_html)
        self.assertIn("<td>&lt;tag&gt;</td><td>x | y | z</td><td>ok</td>", rep_html)

        # XSS 防护：方案卡片渲染不能含任何未转义标签
        plan_html = _render_in_node(view, tab="plans", lang="zh")["view"]
        for bad in ("<script>", "<img ", "<svg", "<iframe", "<b>说明XSS</b>"):
            self.assertNotIn(bad, plan_html)
        self.assertIn("&lt;script&gt;evil()&lt;/script&gt;", plan_html)

    @unittest.skipUnless(shutil.which("node"), "需要本机 node 校验复制语义与改版状态")
    def test_copy_buttons_expose_read_only_semantics_and_exact_payload(self):
        import re
        spaced_cmd = 'optiscout approve 001-C02 --run-dir "C:\\My Projects\\run 01" --offline'
        adopt_cmd = 'optiscout adopt "C:\\My Projects\\run 01" 002-C01'
        plan_cmd = 'optiscout plan "C:\\My Projects\\run 01" --only C01 --offline'
        view = {
            "id": "copy-check",
            "project_name": "demo",
            "status": "done",
            "kind": "run",
            "state": {"status": "done", "incomplete": False},
            "report": {
                "summary": "核实 1 条建议。",
                "counts": {"total": 1, "replace_with_library": 1},
                "items": [{
                    "id": "C01", "title": "替换缓存", "category": "reinvented_wheel", "category_label": "重复造轮子",
                    "verdict": "replace_with_library", "verdict_label": "改用现成库", "status": "verified",
                    "impact": {"level": "med"}, "effort": "low", "risk": "low",
                    "locations": ["cache.py:12"], "problem": "手写淘汰", "expected_gain": "标准库接管", "cost": "确认可哈希",
                    "refs": [{"name": "functools.lru_cache", "url": "https://docs.python.org/3/library/functools.html", "status": "verified", "link_safe": True, "kind": "stdlib"}],
                    "next_cmd": plan_cmd,
                }],
                "top3": [],
                "adopt_libraries": [], "competitors": [], "unverified": [], "rejected": [],
            },
            "patrol": {
                "available": True, "patrol_state": "done", "is_patrol_run": True, "changes": [{
                    "id": "P01", "decision": "act", "change_type": "new_version", "title": "新版本",
                    "previous_version": "1.0", "key_new_value": "2.0", "summary": "有更新",
                    "next_cmd": plan_cmd, "dismiss_cmd": 'optiscout dismiss P01 "暂不需要" --run-dir "C:\\My Projects\\run 01"',
                }],
            },
            "plans": [
                {"id": "001-C02", "title": "待审批", "status": "pending", "allowed_scope": ["a.py"], "verify_commands": [], "metric": {}, "approve_cmd": spaced_cmd, "reject_cmd": 'optiscout reject 001-C02 "需要调整" --run-dir "C:\\My Projects\\run 01"'},
                {"id": "002-C01", "title": "待验收", "status": "approved", "allowed_scope": ["b.py"], "verify_commands": [], "metric": {}},
                {"id": "003-C03", "title": "已批准", "status": "approved", "allowed_scope": ["c.py"], "verify_commands": [], "metric": {}, "improve_cmd": 'optiscout improve "C:\\My Projects\\run 01" 003-C03'},
            ],
            "improvements": [
                {"plan_id": "002-C01", "status": "done", "summary": "完成", "verification": "通过", "adopt_cmd": adopt_cmd, "discard_cmd": 'optiscout discard "C:\\My Projects\\run 01" 002-C01'},
            ],
        }
        view["report"]["top3"] = list(view["report"]["items"])

        btn_re = re.compile(r'<button[^>]*data-act="copy"[^>]*data-copy="([^"]*)"[^>]*>([^<]+)</button>')
        for tab in ("actions", "patrol", "plans"):
            zh_html = _render_in_node(view, tab=tab, lang="zh")["view"]
            en_html = _render_in_node(view, tab=tab, lang="en")["view"]
            zh_btns = btn_re.findall(zh_html)
            en_btns = btn_re.findall(en_html)
            self.assertTrue(zh_btns, f"missing copy buttons in zh {tab}")
            self.assertTrue(en_btns, f"missing copy buttons in en {tab}")
            for _, label in zh_btns:
                self.assertIn("复制", label)
                for misleading in ("确认采纳", "批准方案", "开始改进", "驳回方案"):
                    self.assertNotIn(misleading, label)
            for _, label in en_btns:
                self.assertIn("Copy", label)

        # 验证含空格路径、引号和 --offline 保持原样，且点击复制只反馈“已复制”
        plans_zh = _render_in_node(view, tab="plans", lang="zh")["view"]
        self.assertIn(spaced_cmd.replace('"', "&quot;"), plans_zh)
        self.assertIn(adopt_cmd.replace('"', "&quot;"), plans_zh)
        actions_zh = _render_in_node(view, tab="actions", lang="zh")["view"]
        self.assertIn("可用现成库替代", actions_zh)
        self.assertIn("functools.lru_cache", actions_zh)

        click_script = r"""
const fs = require("fs");
const vm = require("vm");
const code = fs.readFileSync(process.argv[1], "utf8");
const cmd = process.argv[2];
let copied = "", toastEl = { textContent: "", hidden: true };
const listeners = {};
const stub = () => ({ innerHTML: "", textContent: "", hidden: false, dataset: {}, value: "", title: "", style: {}, classList: { toggle(){}, add(){}, remove(){}, contains(){ return false; } }, setAttribute(){}, addEventListener(){}, focus(){}, contains(){ return false; }, querySelector: () => stub(), querySelectorAll: () => [] });
vm.runInNewContext(code, {
  console, URL, URLSearchParams, AbortController, encodeURIComponent, decodeURIComponent,
  setTimeout: () => 0, clearTimeout: () => {}, setInterval: () => 0, clearInterval: () => {},
  localStorage: { getItem: () => "zh", setItem: () => {} },
  navigator: { language: "zh-CN", clipboard: { writeText: async (t) => { copied = t; } } },
  location: { hash: "#" }, history: { replaceState() {} }, window: { addEventListener() {} },
  document: { title: "", documentElement: { dataset: {}, lang: "" }, querySelector: (s) => (s === "#toast" ? toastEl : stub()), querySelectorAll: () => [], addEventListener: (ev, fn) => { listeners[ev] = fn; } },
  fetch: async () => ({ ok: true, status: 200, json: async () => ({ runs: [], projects: [] }) }),
});
const btn = { disabled: false, dataset: { act: "copy", copy: cmd }, textContent: "复制批准命令", classList: { add(){}, remove(){} } };
listeners.click({ target: { closest: () => btn } });
setTimeout(() => {
  process.stdout.write(JSON.stringify({ copied, label: btn.textContent, toast: toastEl.textContent }));
}, 20);
"""
        proc = subprocess.run(["node", "-e", click_script, str(APP_JS), spaced_cmd], capture_output=True, text=True, encoding="utf-8", timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        res = json.loads(proc.stdout)
        self.assertEqual(res["copied"], spaced_cmd)
        self.assertEqual(res["label"], "已复制")
        self.assertEqual(res["toast"], "已复制到剪贴板")

    @unittest.skipUnless(shutil.which("node"), "需要 Node 校验刷新时的可用操作")
    def test_plan_commands_follow_current_run_state(self):
        view = dict(id="run", status="done", kind="run", plans=[
            dict(id="001-C01", status="approved", title="甲", improve_cmd="optiscout improve run 001-C01"),
            dict(id="002-C02", status="approved", title="乙"),
            dict(id="003-C03", status="approved", title="丙"),
            dict(id="004-C04", status="pending", title="丁", approve_cmd="optiscout approve 004-C04"),
        ], improvements=[
            dict(plan_id="002-C02", status="done", adopt_cmd="optiscout adopt run 002-C02"),
            dict(plan_id="003-C03", status="partial", resume_cmd="optiscout improve run 003-C03"),
        ])
        ready = _render_in_node(view)
        self.assertEqual(ready["view"].count('data-act="copy"'), 4)
        self.assertIn("此方案需要人工验收", ready["view"])
        for change in (dict(status="running"), dict(status="partial"), dict(tamper_warning=True),
                       dict(state={"incomplete": True}), dict(dry=True)):
            with self.subTest(change=change):
                blocked = _render_in_node(dict(view, **change))
                self.assertNotIn('data-act="copy"', blocked["view"])
                self.assertNotIn("去验收", blocked["banner"])
                self.assertNotIn("份方案待审批", blocked["banner"])
                self.assertNotIn("份待处理", blocked["tabs"])
        view["improvements"][0]["tamper_warning"] = True
        blocked = _render_in_node(view)
        self.assertNotIn("复制合并命令", blocked["view"])
        self.assertIn("复制续跑命令", blocked["view"])

    @unittest.skipUnless(shutil.which("node"), "需要 Node 校验替代方案")
    def test_replacement_labels_respect_reference_type_and_safety(self):
        ref = dict(status="verified", link_safe=True, url="https://example.org/ref", version="v1.2")
        item = dict(id="C01", status="verified", title="示例", category="performance",
                    verdict="replace_with_library", refs=[
                        dict(ref, kind="article", name="Article"),
                        dict(ref, kind="library", name="Unsafe", link_safe=False),
                        dict(ref, kind="library", name="ApprovedLib")])
        view = dict(id="r", status="done", kind="run", report=dict(items=[item], top3=[item]))
        html = _render_in_node(view, tab="actions", lang="en")["view"]
        self.assertIn("Performance", html)
        alt = html.split('class="sg-lib">')[1].split("</p>")[0]
        self.assertIn("ApprovedLib", alt)
        self.assertNotIn("Article", alt)
        self.assertNotIn("Unsafe", alt)
        self.assertNotIn("vv1.2", html)

    @unittest.skipUnless(shutil.which("node"), "需要本机 node 校验改版后关键状态")
    def test_redesign_key_states_stepper_patrol_branch_and_empty_launcher(self):
        # 1) 已完成运行收起过程步进器；运行中与未完成展示进度或停顿步骤
        done_view = {
            "id": "r-done", "project_name": "demo", "status": "done", "kind": "run",
            "stages": {"scan": {"status": "done"}, "scout": {"status": "done"}, "report": {"status": "done"}},
            "report": {"summary": "完成", "counts": {"total": 0}, "items": [], "top3": [], "competitors": [], "unverified": [], "rejected": []},
            "plans": [], "improvements": [], "patrol": {"available": False},
        }
        self.assertEqual(_render_in_node(done_view, tab="actions")["stepper"], "")
        running_view = dict(done_view, status="running", stages={"scan": {"status": "done"}, "scout": {"status": "running"}},
                            progress={"stage_index": 2, "stage_total": 3, "current": 1, "total": 2, "label": "检索参考中"})
        running_out = _render_in_node(running_view, tab="actions")
        self.assertIn("检索参考中", running_out["stepper"])
        self.assertIn('role="progressbar"', running_out["stepper"])

        # 2) 非 main 分支采纳后显示真实分支名，不误写成“主分支”
        branch_view = dict(done_view, plans=[{"id": "001-C01", "title": "优化", "status": "approved", "allowed_scope": ["a.py"], "verify_commands": [], "metric": {}}],
                           improvements=[{"plan_id": "001-C01", "status": "adopted", "adopted_branch": "release/2.x", "worktree_cleaned": True, "verification": "通过", "summary": "已快进合并到 release/2.x"}])
        branch_html = _render_in_node(branch_view, tab="plans")["view"]
        self.assertIn("已合并到 release/2.x", branch_html)
        self.assertIn("代码保留在 release/2.x", branch_html)
        self.assertNotIn("主分支", branch_html)

        # 3) 巡逻首次建立对照与记录损坏清晰区分
        init_patrol = dict(done_view, kind="patrol", patrol={"available": True, "patrol_state": "done", "is_patrol_run": True, "is_initial_baseline": True, "changes": []})
        init_html = _render_in_node(init_patrol, tab="patrol")["view"]
        self.assertIn("已记录当前版本", init_html)
        self.assertIn("下次巡逻会列出变化", init_html)
        corrupt_patrol = dict(done_view, kind="patrol", patrol={"available": True, "patrol_state": "corrupt", "changes": []})
        self.assertIn("巡逻记录损坏", _render_in_node(corrupt_patrol, tab="patrol")["view"])

        # 4) 空状态只提真实存在的 optiscout-drop.cmd，不提不存在的中文启动器名
        app_js = APP_JS.read_text("utf-8")
        self.assertIn("optiscout-drop.cmd", app_js)
        self.assertNotIn("拖拽文件夹侦察.cmd", app_js)


if __name__ == "__main__":
    unittest.main()
