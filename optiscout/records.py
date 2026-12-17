"""不创建目录的记录查询接口，以及 CLI 与网页面板共用的状态/续跑辅助函数。"""
import json
import os
from collections import deque
from pathlib import Path

from .common import ID_RE, check_path, read
from .winutil import expand


def optional(path):
    try:
        return read(path)
    except (ValueError, OSError):
        return None


def report_is_ready(state) -> bool:
    if not isinstance(state, dict):
        return False
    stages = state.get("stages")
    return isinstance(stages, dict) and isinstance(stages.get("report"), dict) and stages["report"].get("status") == "done"


def _quote_arg(value: str) -> str:
    clean = str(value).replace("\r", " ").replace("\n", " ").replace('"', "")
    return f'"{clean}"'


def extract_resume_options(state=None, fallback=None, *, folder: Path | None = None) -> dict:
    """提取可安全复用的运行选项，严禁将离线/模拟或历史未知模式任务静默升级为真实模型调用。"""
    st = state if isinstance(state, dict) else {}
    saved = st.get("run_options") if isinstance(st.get("run_options"), dict) else {}
    fb = fallback if isinstance(fallback, dict) else {}

    def pick(key, default=None):
        if key in fb and fb[key] not in (None, False, ""):
            return fb[key]
        if key in saved and saved[key] not in (None, False, ""):
            return saved[key]
        return default

    simulated = bool(st.get("simulated"))
    if not simulated and folder is not None:
        for name in ("references.json", "report.json"):
            doc = optional(folder / name)
            if isinstance(doc, dict) and doc.get("simulated"):
                simulated = True
                break

    if isinstance(saved.get("offline"), bool):
        saved_offline = saved["offline"]
    elif st:
        # 历史记录缺少 run_options.offline：除非明确标注 simulated=False，否则默认维持离线，绝不静默升级真执行
        saved_offline = simulated or (st.get("simulated") is not False)
    else:
        saved_offline = False

    offline = bool(fb.get("offline")) or saved_offline
    dry_run = bool(fb.get("dry_run")) or bool(saved.get("dry_run")) or bool(st.get("dry"))
    cfg_path = pick("config")
    only = pick("only")
    max_cand = fb.get("max_candidates")
    if max_cand is None:
        max_cand = saved.get("max_candidates")
    return {
        "offline": offline,
        "dry_run": dry_run,
        "config": str(cfg_path) if cfg_path else None,
        "only": str(only) if only else None,
        "max_candidates": max_cand if type(max_cand) is int and max_cand >= 0 else None,
    }


def build_resume_cmd(
    state=None,
    *,
    fallback_options=None,
    command: str | None = "run",
    target: str | None = None,
    run_dir: str | Path | None = None,
    cli_prog: str = "optiscout",
) -> str | None:
    if not run_dir or command not in ("run", "scan", "scout", "report", "patrol"):
        return None
    folder = Path(run_dir)
    opts = extract_resume_options(state, fallback_options, folder=folder)
    if command == "patrol":
        parts = [cli_prog, "patrol", _quote_arg(target or str(folder))]
        if target:
            parts += ["--run-dir", _quote_arg(str(folder))]
    elif command in ("scout", "report"):
        parts = [cli_prog, command, _quote_arg(str(folder))]
    elif target:
        parts = [cli_prog, command, _quote_arg(target), "--run-dir", _quote_arg(str(folder))]
    else:
        parts = [cli_prog, "run", _quote_arg(str(folder))]
    if opts["offline"]:
        parts.append("--offline")
    if opts["dry_run"]:
        parts.append("--dry-run")
    if opts["config"]:
        parts += ["--config", _quote_arg(opts["config"])]
    if opts["only"]:
        parts += ["--only", _quote_arg(opts["only"])]
    if opts["max_candidates"] is not None:
        parts += ["--max-candidates", str(opts["max_candidates"])]
    return " ".join(parts)


def event_rows(folder, after_seq=0):
    try:
        with (folder / "events.jsonl").open("rb") as stream:
            for line in stream:
                if not line.endswith(b"\n"):
                    continue
                try:
                    event = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                if isinstance(event, dict) and type(event.get("seq")) is int and event["seq"] > after_seq:
                    yield event
    except OSError:
        return


def read_events(run_dir: str | Path, after_seq: int = 0) -> list[dict]:
    return list(event_rows(check_path(Path(run_dir).resolve()), after_seq))


def improvement_paths(folder):
    directory = folder / "improve"
    if directory.is_dir() and not directory.is_symlink() and not directory.is_junction():
        for child in sorted(directory.iterdir()):
            path = child / "evidence.json"
            if (ID_RE.fullmatch(child.name) and not child.is_symlink() and not child.is_junction()
                    and not path.is_symlink() and path.is_file()):
                yield path


def improvement_commands(folder, doc):
    """只从当前目录、已校验编号和状态生成命令，不复用记录中的命令文本。"""
    pid = doc["plan_id"]
    if not ID_RE.fullmatch(pid):
        raise ValueError("计划编号无效")
    args = f"{_quote_arg(folder)} {pid}"
    status = doc.get("status")
    cleaned = bool(doc.get("worktree_cleaned")) or status == "discarded"
    resume = ""
    if status == "partial" and not doc.get("tamper_warning"):
        resume = "optiscout improve " + args
        if doc.get("error_type") == "BudgetExceeded":
            budget = doc.get("budget")
            budget = budget if isinstance(budget, dict) else {}
            calls, chars = budget.get("max_calls"), budget.get("max_input_chars")
            needed = doc.get("required_input_chars")
            reason = doc.get("budget_reason")
            if reason is None:  # 兼容没有记录原因的旧断点，只根据实际预算判断。
                used = budget.get("calls_used")
                if type(used) is int and type(calls) is int and used >= calls:
                    reason = "calls"
                elif type(chars) is int and type(needed) is int and needed > chars:
                    reason = "input_chars"
            if reason in ("calls", "input_chars"):
                resume += f" --max-calls {max(16, 2 * calls) if type(calls) is int else 16}"
                if type(chars) is int and type(needed) is int and needed > chars:
                    resume += f" --max-input-chars {max(needed, chars * 2, 480000)}"
    discard_cmd = "optiscout discard " + args if not cleaned else ""
    discard_label = ("清理工作树（不影响已合并代码）" if status == "adopted" else "放弃并清理") if discard_cmd else ""
    return dict(resume_cmd=resume,
                adopt_cmd="optiscout adopt " + args if status == "done" and not doc.get("tamper_warning") else "",
                discard_cmd=discard_cmd,
                discard_label=discard_label,
                evidence_path=str(Path(folder) / "improve" / pid / "evidence.md"))


def improvements(folder):
    rows = []
    for p in improvement_paths(Path(folder)):
        doc = optional(p)
        if doc and doc.get("plan_id") == p.parent.name:
            cleaned = bool(doc.get("worktree_cleaned")) or doc.get("status") == "discarded"
            doc["worktree_cleaned"] = cleaned
            if cleaned:
                doc["worktree"] = ""
            doc.update(improvement_commands(folder, doc))
            rows.append(doc)
    return rows


def load_run_state(run_dir: str | Path) -> dict:
    folder = check_path(Path(run_dir).resolve())
    parts = {k: optional(folder / f"{k}.json") for k in ("state", "profile", "candidates", "references", "report")}
    from .plan import list_plans
    return dict(**parts, patrol=optional(folder / "patrol.json"), plans=list_plans(folder),
                improvements=improvements(folder),
                run_dir=str(folder), events=list(deque(event_rows(folder), maxlen=100)))


def find_plan_runs(cfg_or_root, pid: str) -> list[str]:
    """按精确大小写扫描所有运行目录中的 plans/<pid>.json，不因 state.json 损坏而漏计。"""
    if not ID_RE.fullmatch(pid):
        return []
    root = cfg_or_root["record_root"] if isinstance(cfg_or_root, dict) else cfg_or_root
    target_name = pid + ".json"
    matches = []
    try:
        root = check_path(Path(expand(root)).resolve())
        if not root.is_dir():
            return []
        for folder in root.iterdir():
            if folder.name == "_projects" or folder.is_symlink() or folder.is_junction() or not folder.is_dir():
                continue
            plans_dir = folder / "plans"
            if plans_dir.is_symlink() or plans_dir.is_junction() or not plans_dir.is_dir():
                continue
            with os.scandir(plans_dir) as entries:
                for entry in entries:
                    if entry.name == target_name:
                        path = Path(entry.path)
                        if not path.is_symlink() and not path.is_junction() and path.is_file():
                            matches.append(str(folder))
                        break
    except OSError as exc:
        raise ValueError("无法完整扫描计划目录，不能确认编号唯一性，请用 --run-dir 指定运行目录") from exc
    return sorted(matches)


def list_runs(cfg_or_root) -> list[dict]:
    root = cfg_or_root["record_root"] if isinstance(cfg_or_root, dict) else cfg_or_root
    root = check_path(Path(expand(root)).resolve())
    if not root.is_dir():
        return []
    result = []
    for folder in root.iterdir():
        if folder.name == "_projects" or folder.is_symlink() or folder.is_junction() or not folder.is_dir():
            continue
        state = optional(folder / "state.json")
        if not state:
            continue
        summary = {k: state.get(k) for k in ("kind", "target", "project_key", "project_name", "created",
                   "updated", "finished", "status", "current_stage", "progress", "tamper_warning")}
        ready = report_is_ready(state)
        report = optional(folder / "report.json") if ready else None
        result.append(dict(summary, run_id=folder.name, run_dir=str(folder),
                           simulated=bool(state.get("simulated") or (report or {}).get("simulated")),
                           has_report=bool(report), counts=(report or {}).get("counts", {})))
    return sorted(result, key=lambda r: (r["created"] or "", r["run_id"]), reverse=True)
