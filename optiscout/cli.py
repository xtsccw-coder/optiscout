import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from .autoconfig import ensure_local_config, find_gh
from .backends import AccountIssue, Backend
from . import differential
from .common import ID_RE, ROOT, check_path, config, local_config_path
from .dependencies import description as dependency_description
from .improve import adopt, discard, improve
from .pipeline import BudgetExceeded, Pipeline, RunOptions
from .plan import (_folder, _load, _state, _validate, approve_plan, measurement_issues, plan,
                   plan_command_items, reject_plan)
from .patrol import dismiss_change, run_patrol
from .privacy import redact
from .records import build_resume_cmd, extract_resume_options, find_plan_runs, list_runs, looks_like_path, optional
from .report import SEVERITY, VERDICT
from .winutil import expand

COMMANDS = ("doctor", "history", "init", "web", "run", "scan", "scout", "report", "probe", "plan", "improve",
            "patrol", "dismiss", "approve", "reject", "adopt", "discard")
VALUE_FLAGS = {"--config", "--run-dir", "--only", "--max-candidates", "--test", "--bench", "--timeout", "--port", "--run",
               "--goal", "--profile-cmd", "--from-patrol", "--max-calls", "--max-input-chars", "--project", "--limit", "--status", "--kind"}
STAGE_META = {"patrol": (1, 1, "巡逻"), "scan": (1, 3, "扫描项目"), "scout": (2, 3, "查找参考"), "report": (3, 3, "生成报告"), "probe": (1, 1, "试查参考")}
ROLE_LABELS = {"planner": "方案员", "patrol_judge": "巡逻评审员", "analyst": "分析员", "scout": "侦察员", "compare": "竞品对比", "judge": "评审员", "web": "网页检索"}
ROLE_LABELS.update(executor="执行者", reviewer="审查员")
PLAN_ACTIONS = ("approve", "reject", "improve", "adopt", "discard")
PLAN_ID_RE = re.compile(r"\d{3,}-[A-Za-z0-9][A-Za-z0-9_-]{0,59}")
KNOWN_STATE_HINTS = (
    "已采纳",
    "独立工作树和分支已清理",
    "无需重复",
    "找不到对应的独立工作树",
    "该计划已停止",
    "尚未通过验证和交叉审查",
    "分离 HEAD",
    "工作区不干净",
    "重新定方案",
    "重新侦察",
    "，请核对后运行 ",
)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        flag = re.search(r"(?<![\w-])--[A-Za-z0-9][\w-]*", message)
        label = "（" + flag[0] + "）" if flag else ""
        raise ValueError(f"参数错误{label}，请用 --help 查看命令和可选项。")

    def format_help(self):
        return (
            super()
            .format_help()
            .replace("usage:", "用法:")
            .replace("options:", "选项:")
            .replace("positional arguments:", "命令和参数:")
            .replace("show this help message and exit", "显示帮助并退出")
        )


def _add_options(target, *, suppress=False, hide_advanced=False):
    default = argparse.SUPPRESS if suppress else None
    basic = target.add_argument_group("常用选项", argument_default=default)
    basic.add_argument("--config", help="指定配置文件（默认自动使用 config.local.json）")
    basic.add_argument("--run-dir", help="指定运行目录，用于断点续跑")
    basic.add_argument("--max-candidates", type=int, help="最多处理多少条候选")
    basic.add_argument("--open", dest="open_report", action="store_true", help="完成后自动打开本地网页面板查看报告")
    basic.add_argument("--json", dest="json_output", action="store_true", help="仅输出单个 JSON 对象（供脚本/前端调用）")

    adv_help = lambda text: argparse.SUPPRESS if hide_advanced else text
    adv = target.add_argument_group(None if hide_advanced else "高级选项", argument_default=default)
    adv.add_argument("--goal", choices=("audit", "speed", "libs"), default=argparse.SUPPRESS if suppress else "audit",
                     help=adv_help("优先检查整体质量、性能或现成库"))
    adv.add_argument("--profile-cmd", help=adv_help("仅在 --goal speed --baseline 时执行这条可信测速命令"))
    adv.add_argument("--keep-worktree", action="store_true", help=adv_help("采纳后保留独立工作树"))
    adv.add_argument("--only", help=adv_help("只处理指定候选编号"))
    adv.add_argument("--verbose-md", action="store_true", help=adv_help("额外生成中间阶段 Markdown"))
    adv.add_argument("--offline", action="store_true", help=adv_help("只用假模型、假数据或本地缓存，不执行基线"))
    adv.add_argument("--dry-run", action="store_true", help=adv_help("只预演，不调模型、不联网、不执行基线"))
    adv.add_argument("--baseline", action="store_true", help=adv_help("执行明确配置的基线命令"))
    adv.add_argument("--test", help=adv_help("测试基线命令"))
    adv.add_argument("--bench", help=adv_help("性能基线命令"))
    adv.add_argument("--timeout", type=float, help=adv_help("基线超时秒数"))


def parser():
    p = Parser(
        prog="optiscout",
        description="optiscout — 持续替你的项目寻找更好的实现（直接传项目目录即可一键侦察：optiscout <目录>）",
    )
    _add_options(p, suppress=False, hide_advanced=True)
    subs = p.add_subparsers(dest="command", required=True, parser_class=Parser)
    descs = {
        "run": "一键侦察项目（可省略子命令，直接写 optiscout <目录>）",
        "history": "查看本地运行记录（只读，默认最近 10 条）",
        "web": "打开本地网页面板（独立窗口，只读查看结论与进度）",
        "doctor": "检查本机模型工具与配置状态（不请求模型）",
        "init": "自动探测本机可用后端并生成 config.local.json（支持 --config 指定目标路径）",
        "scan": "只执行第 1 阶段：项目画像与候选提取",
        "scout": "只执行第 2 阶段：公开参考检索与评审",
        "report": "只执行第 3 阶段：生成中文优化报告",
        "probe": "试查公开检索接口（默认不建运行目录）",
        "patrol": "检查项目和公开参考的变化，首次仅建立基线",
        "dismiss": "驳回本次变化，实质证据更新后可重新提醒",
        "plan": "从已核实候选或巡逻变化生成待审批任务书",
        "approve": "批准指定计划并绑定当前内容与项目基线",
        "reject": "驳回指定计划",
        "improve": "在独立工作树中按批准方案修改、验证和交叉审查",
        "adopt": "将通过审查的改动快进合并到当前分支",
        "discard": "删除指定改进的独立工作树和分支",
    }
    for cmd, desc in descs.items():
        sub = subs.add_parser(cmd, help=desc, description=desc)
        if cmd == "history":
            sub.add_argument("--config", default=argparse.SUPPRESS, help="读取指定配置中的记录根目录")
            sub.add_argument("--json", dest="json_output", default=argparse.SUPPRESS, action="store_true",
                             help="仅输出单个 JSON 对象")
            sub.add_argument("--project", help="按项目目录或项目键筛选")
            sub.add_argument("--kind", choices=("run", "patrol", "probe"), help="只看侦察、巡逻或试查")
            sub.add_argument("--status", choices=("done", "partial", "failed", "running", "cancelled"), help="按运行状态筛选")
            sub.add_argument("--limit", type=int, default=10, help="最多显示多少条，默认 10")
            continue
        _add_options(sub, suppress=True, hide_advanced=False)
        if cmd in ("run", "scan", "scout", "report"):
            sub.add_argument("target", metavar="目标目录" if cmd in ("run", "scan") else "运行目录")
        elif cmd == "patrol":
            sub.add_argument("target", metavar="目标目录")
            sub.add_argument("--broad", action="store_true", help="本次也重跑广泛搜索")
            sub.add_argument("--max-calls", type=int, help="本次模型调用上限")
            sub.add_argument("--max-input-chars", type=int, help="本次模型输入字符上限")
        elif cmd == "plan":
            sub.add_argument("target", nargs="?", metavar="运行目录")
            sub.add_argument("--from-patrol", metavar="变化编号")
        elif cmd in PLAN_ACTIONS:
            sub.add_argument("identifier", nargs="?", metavar="运行目录或计划编号")
            sub.add_argument("extra", nargs="?", metavar="计划编号或理由" if cmd == "reject" else "计划编号")
            if cmd == "reject":
                sub.add_argument("reason", nargs="?", metavar="理由")
            if cmd == "improve":
                sub.add_argument("--max-calls", type=int, help="含已有进度的模型调用上限")
                sub.add_argument("--max-input-chars", type=int, help="含已有进度的模型输入字符上限")
        elif cmd == "dismiss":
            sub.add_argument("identifier", metavar="变化编号")
            sub.add_argument("extra", nargs="?", metavar="理由")
            sub.add_argument("--project", help="目标目录或项目键")
        elif cmd == "probe":
            sub.add_argument("provider", choices=("github", "pypi", "npm", "web", "crates", "go"))
            sub.add_argument("query", metavar="查询词")
        elif cmd == "web":
            sub.add_argument("--port", type=int, default=8772, help="本地端口，默认 8772，被占用时自动换一个")
            sub.add_argument("--browser", action="store_true", help="用默认浏览器打开，不开独立窗口")
            sub.add_argument("--no-open", action="store_true", help="只启动本地只读服务，不自动弹窗")
            sub.add_argument("--run", dest="web_run", help="打开后直接定位到指定运行目录或运行编号")
        elif cmd == "init":
            sub.add_argument("--force", action="store_true", help="覆盖已有的目标配置文件")
    return p


def _format_help_for(command: str | None) -> str:
    p = parser()
    if command:
        for action in p._actions:
            if isinstance(action, argparse._SubParsersAction) and command in action.choices:
                return action.choices[command].format_help()
    return p.format_help()


def _has_flag(argv: list[str], flag: str) -> bool:
    return any(tok == flag or tok.startswith(flag + "=") for tok in argv)


def normalize_argv(argv: list[str]) -> list[str] | None:
    """支持 `optiscout <目录>` 直接开跑、已有运行目录安全续跑、空参数输出简明上手提示。"""
    if not argv:
        return None
    if any(tok in ("-h", "--help") for tok in argv):
        return argv
    has_run_dir = _has_flag(argv, "--run-dir")
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok == "--":
            break
        if tok in VALUE_FLAGS:
            i += 2
            continue
        if tok.startswith("-"):
            i += 1
            continue
        if not tok.strip():
            raise ValueError("目标目录不能为空，请传入有效的项目目录路径。")
        if tok in COMMANDS:
            return argv
        candidate = Path(tok)
        if candidate.is_dir():
            state = optional(candidate / "state.json")
            if (
                not has_run_dir
                and isinstance(state, dict)
                and state.get("kind") != "probe"
                and isinstance(state.get("target"), str)
                and isinstance(state.get("stages"), dict)
            ):
                resumed = extract_resume_options(state, folder=candidate)
                extra: list[str] = []
                if resumed["offline"] and not _has_flag(argv, "--offline"):
                    extra.append("--offline")
                if resumed["dry_run"] and not _has_flag(argv, "--dry-run"):
                    extra.append("--dry-run")
                if resumed["config"] and not _has_flag(argv, "--config"):
                    extra += ["--config", resumed["config"]]
                if resumed["only"] and not _has_flag(argv, "--only"):
                    extra += ["--only", resumed["only"]]
                if resumed["max_candidates"] is not None and not _has_flag(argv, "--max-candidates"):
                    extra += ["--max-candidates", str(resumed["max_candidates"])]
                route = "patrol" if state.get("kind") == "patrol" else "run"
                return argv[:i] + [route, state["target"], "--run-dir", str(candidate.resolve())] + argv[i + 1:] + extra
            return argv[:i] + ["run", tok] + argv[i + 1:]
        if looks_like_path(tok):
            raise ValueError(f"目标目录不存在：{tok}")
        raise ValueError(f"未知命令或不存在的目录：{tok}。若要侦察目录请确认路径存在，或用 --help 查看可用命令。")
    return argv


def apply_saved_resume_options(args, raw_argv: list[str]) -> dict | None:
    """N1：全部显式续跑入口（run/scan --run-dir、scout/report <dir>、直接传目录）共用同一套选项恢复。

    在自动初始化和读取配置之前调用，把原运行记录的 offline/dry_run/config/only/max_candidates 应用到实际 args，
    防止离线或历史未知模式运行被静默升级为真实模型调用。
    """
    if args.command in ("scout", "report", "plan", "improve", "adopt", "discard"):
        resume_dir = Path(args.target)
    elif args.command in ("run", "scan", "patrol") and args.run_dir:
        resume_dir = Path(args.run_dir)
    else:
        return None
    if not resume_dir.is_dir():
        return None
    state = optional(resume_dir / "state.json")
    if not isinstance(state, dict) or state.get("kind") == "probe":
        return None
    saved = extract_resume_options(state, folder=resume_dir)
    if saved["offline"] and not _has_flag(raw_argv, "--offline"):
        args.offline = True
    if saved["dry_run"] and not _has_flag(raw_argv, "--dry-run"):
        args.dry_run = True
    if saved["config"] and not _has_flag(raw_argv, "--config"):
        args.config = saved["config"]
    if saved["only"] and not getattr(args, "from_patrol", None) and not _has_flag(raw_argv, "--only"):
        args.only = saved["only"]
    if saved["max_candidates"] is not None and not _has_flag(raw_argv, "--max-candidates"):
        args.max_candidates = saved["max_candidates"]
    return state


def print_quickstart():
    print("optiscout — 持续替你的项目寻找更好的实现（做法升级的 Dependabot）")
    print("  直接侦察项目：optiscout <项目目录>      （拖拽一键侦察请用 optiscout-drop.cmd）")
    print("  打开网页面板：optiscout web             （独立窗口，只读查看结论与实时进度）")
    print("  自动探测配置：optiscout init            （检查环境用 optiscout doctor，完整帮助用 --help）")


def doctor(cfg):
    data = {}
    for name, options in cfg["backends"].items():
        ok, info = Backend(name, options).check()
        data[name] = dict(ok=ok, info=redact(info))
    return data


def _history(cfg, args):
    def clean(value):
        if not isinstance(value, str):
            return ""
        return re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", redact(value))

    rows = list_runs(cfg, project=args.project, kind=args.kind, status=args.status, limit=args.limit)
    result = []
    for row in rows:
        keys = ("run_id", "run_dir", "project_key", "project_name", "created", "status", "kind", "current_stage")
        item = {key: clean(row.get(key)) for key in keys}
        item.update(simulated=row["simulated"], dry=row["dry"], has_report=row["has_report"],
                    tamper_warning=bool(row["tamper_warning"]))
        result.append(item)
    return dict(runs=result, count=len(result))


def _print_history(data):
    kinds = {"run": "侦察", "patrol": "巡逻", "probe": "试查"}
    statuses = {"done": "已完成", "partial": "未完成", "failed": "失败", "running": "进行中"}
    if not data["runs"]:
        print("没有符合条件的本地记录。请确认筛选条件和 --config 指向的记录根目录。")
    for row in data["runs"]:
        labels = [kinds.get(row["kind"], "未知类型"), statuses.get(row["status"], "状态未知")]
        for key, label in (("dry", "预演"), ("simulated", "模拟"), ("tamper_warning", "检测到改动")):
            if row[key]:
                labels.append(label)
        print(row["created"].replace("T", " "), row["project_name"] or row["run_id"], " · ".join(labels))
        print("  " + row["run_dir"])


class ProgressPrinter:
    def __init__(self, stream=None):
        self.stream = stream or sys.stdout
        self._last_search = ""

    def __call__(self, row: dict):
        event = row.get("event")
        stage = row.get("stage") or ""
        idx, total, label = STAGE_META.get(stage, (0, 3, stage or "运行"))
        prefix = f"[{idx}/{total} {label}]" if idx else "[optiscout]"
        msg = row.get("message") or ""
        data = row.get("data") or {}
        line = None
        if stage == "improve":
            if event in ("improve_start", "baseline_done", "check_done", "round_committed", "round_done",
                         "pivot", "early_stop", "commit_squashed", "verification_done", "rework", "model_start"):
                phase = ROLE_LABELS.get(data.get("role"), "改进")
                line = f"[{phase}·第 {row['current']} 轮] {msg}"
                attempt = data.get("attempt")
                if isinstance(attempt, str) and attempt.strip():
                    brief = " ".join(attempt.split())
                    if len(brief) > 60:
                        brief = brief[:59].rstrip() + "…"
                    line += f"｜尝试：{brief}"
        elif event == "stage_start":
            line = f"{prefix} {msg}…"
        elif event == "stage_reuse":
            line = f"{prefix} 已完成，直接复用上次结果"
        elif event == "scan_profile":
            line = f"{prefix} 已扫描 {data.get('files', 0)} 个文本文件（{data.get('lines', 0)} 行），正在分析优化点…"
        elif event == "model_start":
            role = ROLE_LABELS.get(data.get("role", ""), data.get("role", "模型"))
            line = f"  · 正在请 {role} 分析，请稍候…"
        elif event == "search_query":
            provider = data.get("provider", "")
            key = f"{stage}:{provider}:{msg}"
            if key != self._last_search:
                self._last_search = key
                line = f"  · 公开检索（{provider}）：{msg}"
        elif event == "candidate_progress":
            cur, tot = row.get("current"), row.get("total")
            line = f"{prefix} 正在评审参考方案（{cur}/{tot}）…" if tot else f"{prefix} {msg}"
        elif event == "stage_done":
            line = f"{prefix} 完成"
        elif event in ("tamper_detected", "budget_exceeded"):
            line = f"[警告] {msg}"
        if line:
            print(line, file=self.stream, flush=True)


def print_summary(report_data: dict, run_dir: str | None):
    print("")
    print("=== 一句话结论 ===")
    print(report_data.get("summary") or "侦察完成。")
    top3 = report_data.get("top3") or []
    if top3:
        print("")
        print("=== 最值得做的事（Top 3） ===")
        for idx, item in enumerate(top3, 1):
            badge = "【别自己写了，用现成库】" if item.get("verdict") == "replace_with_library" else f"[{item.get('verdict_label', '')}]"
            warn = " [许可警示: GPL/AGPL只借思路]" if item.get("has_gpl_warning") else ""
            print(f"{idx}. {item['id']} · {item['title']} {badge}{warn}")
            print(f"   现在哪里不好：{item.get('problem', '待确认')}")
            print(f"   换了能好多少：{item.get('expected_gain', '待确认')}")
            print(f"   代价是什么　：{item.get('cost', '待确认')}")
            if item.get("next_cmd"):
                print(f"   下一步命令：{item['next_cmd']}")
    if run_dir:
        print("")
        print(f"完整报告：{Path(run_dir) / 'report.md'}")
        print(f'网页面板：optiscout web --run "{run_dir}"')


def error_info(
    exc,
    *,
    run_dir: str | None = None,
    target: str | None = None,
    command: str | None = None,
    state: dict | None = None,
    fallback_options: dict | None = None,
):
    resume_cmd = build_resume_cmd(
        state,
        fallback_options=fallback_options,
        command=command,
        target=target,
        run_dir=run_dir,
    )
    hint = "请核对配置和目录状态，或用下方续跑命令继续。" if resume_cmd else "请核对配置和目录状态。"
    if isinstance(exc, FileNotFoundError):
        message = f"找不到文件 {exc.filename or str(exc)}"
        hint = "请检查路径和文件名，或移除 --config 使用默认配置。"
    elif isinstance(exc, json.JSONDecodeError):
        message = f"{getattr(exc, 'filename', 'JSON 文件')} 第 {exc.lineno} 行第 {exc.colno} 列格式错误"
        hint = "请检查双引号、括号和多余逗号；如是本机配置损坏，可删掉后运行 optiscout init 重建。"
    elif isinstance(exc, PermissionError):
        message = f"目录或文件没有访问权限：{exc.filename or redact(exc)}"
        hint = "请确认文件未被占用，且当前账号有读写权限。"
    elif isinstance(exc, KeyboardInterrupt):
        message = "已手动中断，已完成阶段和模型答卷均已自动保存"
        hint = "可直接运行续跑命令从断点继续。"
    elif isinstance(exc, AccountIssue):
        message = redact(exc)
        hint = "处理好账号或额度问题后，运行下方续跑命令。" if resume_cmd else "处理好账号或额度问题后再试。"
    elif isinstance(exc, BudgetExceeded):
        message = redact(exc) or "已达到本次预算上限，未查完，已保留当前进度"
        hint = "稍后可使用续跑命令继续完成剩余检查。"
    else:
        message = redact(exc) or "执行失败"
        if "已保留现场" in message:
            hint = "目标项目在只读侦察期间发生改动，本次结果已作废且未自动回滚；请人工核对改动后另建运行目录。"
            resume_cmd = None
        elif "另建运行目录重新扫描" in message:
            hint = "新一轮请去掉 --run-dir 或指定新的运行目录。"
            resume_cmd = None
        elif "签名" in message:
            hint = "请确认 agy.exe 为官方正版安装包，再运行 optiscout doctor 复查。"
        elif "额度" in message or "限流" in message or "429" in message:
            hint = "当前模型后端额度用完或触发限流（已按规矩停止未自动重试），请稍候或切换后端后使用续跑命令继续。"
        elif "网关" in message:
            hint = "请先启动本机网关服务，确认端口在线后再使用续跑命令继续。"
        elif "超时" in message:
            hint = "模型或外部检索响应超时，可直接运行续跑命令（已完成步骤会自动复用）。"
        elif "未找到可执行文件" in message or "后端未配置" in message or "未探测到允许自动选用" in message:
            hint = "运行 optiscout init 自动探测本机工具，或运行 optiscout doctor 查看缺失项。"
        elif "preview/" in message:
            hint = f"请对原运行目录（不含 preview/）执行 {command}。"
        elif "请先完成 scan" in message:
            hint = "请先对目标项目执行 optiscout <项目目录> 或 optiscout scan <项目目录>。"
        elif any(token in message for token in KNOWN_STATE_HINTS):
            hint = ""
    info = dict(type=type(exc).__name__, message=redact(message), hint=hint)
    if resume_cmd:
        info["resume_cmd"] = resume_cmd
    return info


def _open_panel_for_run(run_dir: str | None, *, cfg_path: str | None = None, cfg: dict | None = None):
    if not run_dir:
        return
    run_path = Path(run_dir).resolve()
    rec_root = Path(expand((cfg or {}).get("record_root") or "~/.optiscout/runs")).resolve()
    same_root = run_path.parent == rec_root
    try:
        from .webui import DEFAULT_PORT, open_window, panel_profile, panel_url, ping

        if same_root and ping(DEFAULT_PORT, expected_root=rec_root):
            open_window(panel_url(DEFAULT_PORT, run_path.name), panel_profile(cfg))
            return
    except Exception:
        pass
    launcher = ROOT / "optiscout_ui.pyw"
    if os.name == "nt" and launcher.is_file():
        pyw = Path(sys.executable).with_name("pythonw.exe")
        exe = str(pyw) if pyw.is_file() else sys.executable
        flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        cmd = [exe, "-B", "-X", "utf8", str(launcher)]
        if cfg_path:
            cmd += ["--config", str(Path(cfg_path).resolve())]
        cmd += ["--run", str(run_path)]
        try:
            subprocess.Popen(
                cmd,
                cwd=str(ROOT),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=flags,
            )
            return
        except OSError:
            pass
    report_file = run_path / "report.md"
    if os.name == "nt" and report_file.is_file():
        try:
            os.startfile(str(report_file))
        except OSError:
            pass


def _maybe_auto_init(args, *, machine: bool):
    if args.config or args.offline or args.dry_run:
        return None
    if local_config_path(ROOT).is_file():
        return None
    info = ensure_local_config()
    if info["created"]:
        if not machine:
            print(f"首次运行：已自动探测本机后端并生成配置（{info['summary']}）。", flush=True)
        return info
    if not info["existed_before"]:
        raise RuntimeError(info["missing_hint"] or info["summary"])
    return info


def _args_resume_options(args) -> dict:
    if args is None:
        return {}
    return {
        "offline": bool(getattr(args, "offline", False)),
        "dry_run": bool(getattr(args, "dry_run", False)),
        "config": str(Path(args.config).resolve()) if getattr(args, "config", None) else None,
        "only": getattr(args, "only", None),
        "max_candidates": getattr(args, "max_candidates", None),
    }


def resolve_plan_args(args):
    first, second, folder = args.identifier, args.extra, args.run_dir
    reason = getattr(args, "reason", None)
    if not first or not first.strip():
        raise ValueError(f"请运行 optiscout {args.command} <运行目录> <计划编号>")
    if args.command == "reject" and not reason and second is not None:
        first_is_plan = bool(PLAN_ID_RE.fullmatch(first))
        if folder is not None and first_is_plan:
            reason, second = second, None
        elif not (looks_like_path(first) or Path(first).is_dir()
                  or (not first_is_plan and PLAN_ID_RE.fullmatch(second))):
            reason, second = second, None
    if second is not None:
        if folder is not None:
            raise ValueError("运行目录重复指定")
        folder, pid = first, second
    else:
        pid = first
    if not ID_RE.fullmatch(pid):
        raise ValueError("计划编号无效")
    if folder is None:
        matches = find_plan_runs(config(args.config), pid)
        if len(matches) != 1:
            raise ValueError("计划不存在或编号不唯一，请用 --run-dir 指定运行目录")
        folder = matches[0]
    if not folder.strip():
        raise ValueError("运行目录不能为空")
    args.target, args.plan_id, args.reason = folder, pid, reason or ""


def _print_plan_commands(doc):
    if spec := doc.get("comparison"):
        differential.validate(spec)
        print(differential.note(spec))
        print("批准后会额外调用被测函数，请确认生成的输入不会产生副作用。")
    if doc.get("measurement_note"):
        print(redact(doc["measurement_note"]))
    for _, warning in measurement_issues(doc):
        print(redact(warning))
    for kind, cmd, note in plan_command_items(doc):
        if note:
            print(f"[{kind}] {redact(note)}")
            print(f"  命令：{redact(cmd)}")
        else:
            print(kind, redact(cmd))


def print_improvement(data):
    print(data["summary"])
    cleaned = bool(data.get("worktree_cleaned")) or data.get("status") == "discarded"
    if not cleaned and data.get("branch"):
        print("分支", data["branch"])
    print("改动文件", "、".join(data["changed_files"]) or "无")
    print("验证", data["verification"])
    review = data.get("review") or {}
    print("审查", VERDICT.get(review.get("verdict"), "尚未通过"))
    is_done = data.get("status") == "done"
    if is_done:
        for row in review.get("issues", []):
            print("  -", SEVERITY.get(row["severity"], "待定"), row["message"])
    print("证据：", data["evidence_path"])
    warnings = [v for v in data["warnings"] if v != data["summary"]]
    if warnings:
        print("告警：")
        for value in warnings:
            print("  -", value)
    if is_done and data["manual_acceptance"]:
        print("人工验收：")
        for value in data["manual_acceptance"]:
            print("  -", value)
    discard_title = data.get("discard_label") or (
        "清理工作树（不影响已合并代码）" if data.get("status") == "adopted" else "放弃并清理"
    )
    for key, title in (("resume_cmd", "续跑"), ("adopt_cmd", "确认采纳合并"), ("discard_cmd", discard_title)):
        if data[key]:
            print(title + "：", data[key])


def print_delivery(command, data):
    print(data["summary"])
    if command == "adopt" and data.get("discard_cmd"):
        label = data.get("discard_label") or "清理工作树（不影响已合并代码）"
        print(label + "：", data["discard_cmd"])
    elif command == "discard" and data.get("evidence_path"):
        print("证据：", data["evidence_path"])


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    machine = "--json" in raw_argv
    pipeline = None
    args = None
    command = next((a for a in raw_argv if a in COMMANDS), None)
    target_arg = None
    output = dict(ok=True, command=command, run_dir=None, status="done", data={}, error=None)
    preview = "preview/ 仅用于预演查询和提示词预览，如需生成报告请对原运行目录执行 report"
    exit_code = 0
    try:
        if machine and any(tok in ("-h", "--help") for tok in raw_argv):
            output["data"] = dict(help=_format_help_for(command))
            print(json.dumps(output, ensure_ascii=False, allow_nan=False))
            return 0
        normalized = normalize_argv(raw_argv)
        if normalized is None:
            print_quickstart()
            return 0
        args, trailing = parser().parse_known_args(normalized)
        if trailing:
            if (args.command in ("dismiss", "reject") and not args.extra and len(trailing) == 1
                    and not trailing[0].startswith("-")):
                args.extra = trailing[0]
            else:
                Parser().error(" ".join(trailing))
        command = output["command"] = args.command
        target_arg = getattr(args, "target", None)
        if command in PLAN_ACTIONS:
            # argparse 默认用最后一次赋值覆盖前一次，需同时检查子命令前后的选项。
            options = normalized[:normalized.index("--")] if "--" in normalized else normalized
            if sum(tok.partition("=")[0] == "--run-dir" for tok in options) > 1:
                raise ValueError("运行目录重复指定")
        if command == "improve" and args.identifier is None:
            output["data"] = dict(help=_format_help_for(command))
            print(json.dumps(output, ensure_ascii=False) if machine else output["data"]["help"])
            return 0
        if command in PLAN_ACTIONS:
            resolve_plan_args(args)
            target_arg = args.target
        if command == "plan" and target_arg is None:
            if args.run_dir and (Path(args.run_dir) / "state.json").is_file():
                target_arg = args.target = args.run_dir
            elif args.run_dir and not args.only and not args.from_patrol:
                # 兼容旧版只传 --run-dir 的命令发现请求，不创建任何产物。
                output["data"] = dict(help=_format_help_for(command))
                print(json.dumps(output, ensure_ascii=False) if machine else output["data"]["help"])
                return 0
        # N8：解析后、自动初始化前统一校验需要目标/运行目录的命令非空
        if command in ("run", "scan", "scout", "report", "patrol", "plan"):
            if target_arg is None or not str(target_arg).strip():
                raise ValueError("运行目录不能为空" if command in ("scout", "report", "plan") else "目标目录不能为空")
        if command == "init":
            force = bool(getattr(args, "force", False))
            target_cfg = check_path(Path(args.config).resolve()) if args.config else None
            info = ensure_local_config(target_cfg, force=force)
            output["data"] = info
            # N6：非 --force 首次找不到可用后端，或 --force 强制重生成失败，均返回非零退出码（且保留既有有效配置）
            if not info["created"] and (force or not info["existed_before"]):
                output.update(ok=False, status="failed", error=dict(
                    type="RuntimeError", message=info["summary"], hint=info["missing_hint"]
                ))
                exit_code = 1
            if not machine:
                if info["created"]:
                    print(f"已生成配置文件：{redact(info['path'])}")
                    print(f"推荐分工：{info['summary']}")
                elif force:
                    print(info["missing_hint"] or info["summary"], file=sys.stderr)
                    if info["existed_before"]:
                        print(f"原配置文件已保留未改动：{redact(info['path'])}", file=sys.stderr)
                elif info["existed_before"]:
                    print(f"已存在配置文件：{redact(info['path'])}（如需重新探测覆盖请加 --force）")
                else:
                    print(info["missing_hint"], file=sys.stderr)
            if machine:
                print(json.dumps(output, ensure_ascii=False, allow_nan=False))
            return exit_code
        if command == "web":
            if machine:
                raise ValueError("web 命令启动本地常驻面板服务，不支持 --json 单对象输出模式")
            cfg = config(args.config)
            from .webui import serve

            mode = "none" if args.no_open else "browser" if args.browser else "window"
            return serve(cfg, port=args.port, open_mode=mode, initial_run=args.web_run)
        # N1：在自动初始化与加载配置之前，对所有续跑入口统一恢复原运行的安全选项
        if command in ("run", "scan", "scout", "report", "patrol", "plan", "improve", "adopt", "discard"):
            apply_saved_resume_options(args, raw_argv)
        if command in ("run", "scan", "scout", "patrol"):
            _maybe_auto_init(args, machine=machine)
        cfg = config(args.config)
        if command == "history":
            output["data"] = _history(cfg, args)
            if not machine:
                _print_history(output["data"])
        elif command == "doctor":
            output["data"] = doctor(cfg)
            if not machine:
                print("仅检查本机文件、签名、配置和本地端口表，未请求模型或验证登录。")
                for name, row in output["data"].items():
                    print(f"{name} [{'通过' if row['ok'] else '不可用'}] {row['info']}")
                gh_exe = find_gh()
                print(f"gh [{'通过' if gh_exe else '未安装'}] " + ("GitHub 搜索走高限额接口" if gh_exe else "未安装，自动走匿名接口"))
                if not args.config and not local_config_path(ROOT).is_file():
                    print("提示：尚未生成 config.local.json，运行 `optiscout init` 或直接侦察目录即可自动探测生成。")
        elif command == "patrol":
            opts = RunOptions.from_args(args)
            opts.on_event = None if machine else ProgressPrinter()
            data = run_patrol(opts, cfg, force_broad=args.broad, max_calls=args.max_calls,
                              max_input_chars=args.max_input_chars)
            output.update(data=data, run_dir=data["run_dir"], ok=data["ok"], status=data["status"])
            if not data["ok"]:
                error = data["error"]
                if error["type"] == "KeyboardInterrupt":
                    raise KeyboardInterrupt()
                if error["type"] == "BudgetExceeded":
                    raise BudgetExceeded(error["message"])
                if error["type"] == "AccountIssue":
                    raise AccountIssue(error["message"])
                raise RuntimeError(error["message"])
            if not machine:
                print(data["summary"], data["report_path"])
                for line in dependency_description(data["project_changes"].get("dependency_delta"), limit=3):
                    print("  " + re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", line))
                for row in data["pushed"]:
                    print(row["id"], row["summary"], row["next_cmd"])
        elif command == "plan":
            output["run_dir"] = str(Path(args.target).resolve())
            data = plan(args.target, only=args.only, from_patrol=args.from_patrol, cfg=cfg,
                        offline=args.offline, dry_run=args.dry_run, on_event=None if machine else ProgressPrinter())
            output["data"] = data
            if not machine:
                print(data.get("message") or f"已生成待审批计划 {data['id']}　{Path(args.target) / data['md_file']}")
                if not data.get("dry_run"):
                    _print_plan_commands(data)
                if data.get("allow_delete"):
                    print("允许删除", "、".join(data["allow_delete"]))
        elif command == "dismiss":
            project = args.project
            by_path = project and Path(project).is_dir()
            data = dismiss_change(args.identifier, args.extra or "", cfg=cfg if args.config or not args.run_dir else None,
                                  target=project if by_path else None, project_key=None if by_path else project,
                                  run_dir=args.run_dir)
            output.update(run_dir=data["run_dir"], data=data)
            if not machine:
                print("已驳回变化", args.identifier)
        elif command in ("approve", "reject"):
            folder, pid = args.target, args.plan_id
            output["run_dir"] = str(Path(folder).resolve())
            if not machine and command == "approve":
                directory = _folder(folder)
                doc, _, _ = _load(directory, pid)
                _validate(doc, check_path(Path(_state(directory)["target"]).resolve()), check_measurements=False)
                _print_plan_commands(doc)
            output["data"] = (approve_plan(folder, pid) if command == "approve"
                              else reject_plan(folder, pid, args.reason))
            if not machine:
                print("已批准计划" if command == "approve" else "已驳回计划", pid)
                if command == "approve" and output["data"].get("baseline_head"):
                    print(f'optiscout improve "{output["run_dir"]}" {pid}')
        elif command in ("improve", "adopt", "discard"):
            output["run_dir"] = str(Path(args.target).resolve())
            if args.dry_run:
                raise ValueError("预演模式不允许修改工作树或分支")
            if command == "improve":
                data = improve(args.target, args.plan_id, cfg=cfg, offline=args.offline,
                               on_event=None if machine else ProgressPrinter(),
                               max_calls=args.max_calls, max_input_chars=args.max_input_chars)
            elif command == "adopt":
                data = adopt(args.target, args.plan_id, cfg=cfg, cleanup=not getattr(args, "keep_worktree", False))
            else:
                data = discard(args.target, args.plan_id)
            output["data"] = data
            if data["status"] in ("failed", "partial"):
                exit_code = 1
                output.update(ok=False, status=data["status"], error=dict(
                    type=data["error_type"], message=data["summary"], resume_cmd=data["resume_cmd"],
                    hint=("处理好账号或额度问题后，运行续跑命令。" if data.get("budget_reason") == "backend"
                          and data["resume_cmd"] else "请核对 evidence.md 和独立工作树")))
            if not machine:
                if command == "improve":
                    print_improvement(data)
                else:
                    print_delivery(command, data)
        else:
            if command == "probe":
                args.target = "."
            opts = RunOptions.from_args(args)
            if not machine and command != "probe":
                opts.on_event = ProgressPrinter(sys.stdout)
            pipeline = Pipeline(opts, cfg)
            output["run_dir"] = None if pipeline._ephemeral else str(pipeline.folder)
            if not machine and not pipeline._ephemeral:
                print("运行目录", redact(pipeline.folder), flush=True)
            pipeline.execute()
            output["data"] = pipeline.result()
            if not machine and command not in ("probe", "report"):
                usage = pipeline.state["model_usage"]
                print(f"本次调用模型 {usage['calls']} 次，输入约 {usage['input_chars']} 字符。")
            if command == "probe":
                if not machine:
                    hits = pipeline.probe_data["results"]
                    note = "（未创建运行目录，如需落盘请传 --run-dir）" if not output["run_dir"] else f"（已记录到 {redact(output['run_dir'])}）"
                    print(f"查询状态 {pipeline.probe_data['query_status']}，共 {len(hits)} 项 {note}")
                    for hit in hits:
                        print(json.dumps(hit, ensure_ascii=False))
            else:
                if pipeline.state.get("preview_of") and command == "scout":
                    output["data"]["message"] = preview
                if not machine:
                    print("预演完成" if args.dry_run else "完成", output["data"]["report_path"] or "")
                    if "message" in output["data"]:
                        print(preview)
                    if output["data"].get("report") and command in ("run", "report") and not args.dry_run:
                        print_summary(output["data"]["report"], output["run_dir"])
                        if args.open_report:
                            _open_panel_for_run(output["run_dir"], cfg_path=args.config, cfg=cfg)
    except (Exception, KeyboardInterrupt) as exc:
        if pipeline is not None:
            pipeline.close()
        is_partial = isinstance(exc, (KeyboardInterrupt, BudgetExceeded))
        status = "partial" if is_partial else "failed"
        exit_code = 130 if isinstance(exc, KeyboardInterrupt) else 1
        err = error_info(
            exc,
            run_dir=output["run_dir"],
            target=target_arg,
            command=command,
            state=pipeline.state if pipeline is not None else None,
            fallback_options=_args_resume_options(args),
        )
        output.update(ok=False, status=status, data=None, error=err)
        if not machine:
            print("未完成：" + err["message"], file=sys.stderr)
            if err.get("hint"):
                print("建议：" + err["hint"], file=sys.stderr)
            if err.get("resume_cmd"):
                print("续跑命令：" + err["resume_cmd"], file=sys.stderr)
    if machine:
        print(json.dumps(output, ensure_ascii=False, allow_nan=False))
    return exit_code
