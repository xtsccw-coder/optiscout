"""不创建目录的记录查询接口，以及 CLI 与网页面板共用的状态/续跑辅助函数。"""
import json
import os
from pathlib import Path

from .common import ID_RE, check_path, read
from .winutil import expand


def record_root(cfg: dict) -> Path:
    return check_path(Path(expand(cfg["record_root"])).resolve())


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


def looks_like_path(value: str) -> bool:
    return any(sep in value for sep in ("\\", "/", ":")) or value.startswith(".")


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


def patrol_state_name(state):
    """旧记录保留在原位。新基线、驳回和去重记录按模拟与离线模式分开。"""
    opts = state.get("run_options")
    if not isinstance(opts, dict) or type(state.get("simulated")) is not bool or type(opts.get("offline")) is not bool:
        return "patrol_state.json"
    mode = "simulated" if state["simulated"] else "live"
    network = "offline" if opts["offline"] else "online"
    return f"patrol_state.{mode}.{network}.json"


def run_mode_args(opts):
    """新巡逻和续跑都保留模式与配置，候选范围仅在续跑继承。"""
    parts = []
    if opts["offline"]:
        parts.append("--offline")
    if opts["dry_run"]:
        parts.append("--dry-run")
    if opts["config"]:
        parts += ["--config", _quote_arg(opts["config"])]
    return parts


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
    parts.extend(run_mode_args(opts))
    if opts["only"]:
        parts += ["--only", _quote_arg(opts["only"])]
    if opts["max_candidates"] is not None:
        parts += ["--max-candidates", str(opts["max_candidates"])]
    return " ".join(parts)


def _event(line):
    try:
        row = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if isinstance(row, dict) and type(row.get("seq")) is int:
        return row
    return None


def event_rows(folder, after_seq=0):
    try:
        with (folder / "events.jsonl").open("rb") as stream:
            for line in stream:
                if line.endswith(b"\n") and (row := _event(line)) and row["seq"] > after_seq:
                    yield row
    except OSError:
        return


def _reverse_lines(stream, chunk_size=65536):
    """倒序读取由换行符结束的完整行。跨块的字节先拼接，避免拆坏 UTF-8。"""
    pos = stream.seek(0, os.SEEK_END)
    fragments = None  # 找到首个换行符前，跳过末尾尚未写完的内容。
    while pos:
        size = min(chunk_size, pos)
        pos -= size
        stream.seek(pos)
        chunk = stream.read(size)
        if len(chunk) != size:
            raise OSError("读取时日志发生截断")
        parts = chunk.split(b"\n")
        if len(parts) == 1:
            if fragments is not None:
                fragments.append(chunk)
            continue
        if fragments is not None:
            fragments.append(parts[-1])
            yield b"".join(reversed(fragments))
        yield from reversed(parts[1:-1])
        fragments = [parts[0]]
    if fragments is not None:
        yield b"".join(reversed(fragments))


def recent_events(folder, limit=100):
    """面板只需最近一页。跳过损坏行后继续向前补足，输出仍按写入顺序排列。"""
    if limit <= 0:
        return []
    rows = []
    try:
        with (folder / "events.jsonl").open("rb") as stream:
            for line in _reverse_lines(stream):
                if (row := _event(line)) and row["seq"] > 0:
                    rows.append(row)
                    if len(rows) == limit:
                        break
    except OSError:
        return []
    rows.reverse()
    return rows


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


def _action_blocked(plan, doc):
    """已完成的验收和暂停的改进都必须仍对应当时批准的任务书。"""
    if doc.get("status") not in ("done", "partial"):
        return ""
    if not plan:
        return "找不到对应任务书，请核对记录。"
    if plan.get("effective_status") == "rejected":
        return "该方案已驳回，请重新定方案。"
    if plan.get("effective_status") != "approved":
        return plan.get("stale_reason") or "该方案没有有效批准，请核对任务书。"
    if not doc.get("content_digest") or doc["content_digest"] != plan.get("content_digest"):
        return "改进记录与当前任务书不一致，请重新定方案。"
    return ""


def improvements(folder, *, plans=None):
    if plans is None:
        # 报告和证据刷新也必须按当前任务书重算操作门禁。否则任务书
        # 在改进完成后失效时，磁盘里的旧报告可能暂时保留续跑或采纳命令。
        from .plan import list_plans
        plans = list_plans(folder)
    by_id = {plan["id"]: plan for plan in plans} if plans is not None else None
    rows = []
    for p in improvement_paths(Path(folder)):
        doc = optional(p)
        if doc and doc.get("plan_id") == p.parent.name:
            cleaned = bool(doc.get("worktree_cleaned")) or doc.get("status") == "discarded"
            doc["worktree_cleaned"] = cleaned
            if cleaned:
                doc["worktree"] = ""
            doc.update(improvement_commands(folder, doc))
            doc.pop("action_blocked", None)
            if by_id is not None and (reason := _action_blocked(by_id.get(doc["plan_id"]), doc)):
                doc.update(action_blocked=reason, resume_cmd="", adopt_cmd="")
            rows.append(doc)
    return rows


def load_run_state(run_dir: str | Path) -> dict:
    folder = check_path(Path(run_dir).resolve())
    parts = {k: optional(folder / f"{k}.json") for k in ("state", "profile", "candidates", "references", "report")}
    from .plan import list_plans
    from .report import attach_improvements
    plans = list_plans(folder)
    changes = improvements(folder, plans=plans)
    report = parts["report"]
    if report and isinstance(report.get("markdown"), str) and (changes or report.get("improvements")):
        attach_improvements(report, folder, rows=changes)
    return dict(**parts, patrol=optional(folder / "patrol.json"), plans=plans,
                improvements=changes,
                run_dir=str(folder), events=recent_events(folder))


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


def _run_document(path):
    try:
        if path.is_symlink() or path.is_junction() or not path.is_file():
            return None
        return optional(path)
    except (OSError, RecursionError):
        return None


def list_runs(cfg_or_root, *, project=None, kind=None, status=None, limit=None) -> list[dict]:
    """先按状态筛选、排序和截取，再读取入选的报告。指定目录只比较路径，不重扫项目。"""
    if limit is not None and (type(limit) is not int or limit <= 0):
        raise ValueError("历史记录条数必须为正整数")
    if project is not None and not str(project).strip():
        raise ValueError("项目目录或项目键不能为空")
    project = str(project) if project is not None else None
    target = Path(project).expanduser().resolve() if project else None
    root = cfg_or_root["record_root"] if isinstance(cfg_or_root, dict) else cfg_or_root
    root = check_path(Path(expand(root)).resolve())
    if not root.is_dir():
        return []
    records = []
    for folder in root.iterdir():
        if folder.name == "_projects" or folder.is_symlink() or folder.is_junction() or not folder.is_dir():
            continue
        state = _run_document(folder / "state.json")
        if not state:
            continue
        if (kind and state.get("kind") != kind) or (status and state.get("status") != status):
            continue
        if project and state.get("project_key") != project:
            # target 在写入时已规范化，不解析记录里提供的外部路径。
            if not isinstance(state.get("target"), str) or Path(state["target"]) != target:
                continue
        summary = {k: state.get(k) for k in ("kind", "target", "project_key", "project_name", "created",
                   "updated", "finished", "status", "current_stage", "progress", "tamper_warning")}
        if not isinstance(summary["created"], str):
            summary["created"] = ""
        records.append(dict(summary, run_id=folder.name, run_dir=str(folder), dry=bool(state.get("dry")),
                            simulated=bool(state.get("simulated")), has_report=report_is_ready(state)))
    records.sort(key=lambda r: (r["created"], r["run_id"]), reverse=True)
    selected = records[:limit]
    for row in selected:
        report = _run_document(Path(row["run_dir"]) / "report.json") if row["has_report"] else None
        row["has_report"] = bool(report)
        row["simulated"] |= bool((report or {}).get("simulated"))
        row["counts"] = (report or {}).get("counts", {})
    return selected
