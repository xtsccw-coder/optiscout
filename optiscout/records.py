"""不创建目录的记录查询接口，以及 CLI 与网页面板共用的状态/续跑辅助函数。"""
import json
from collections import deque
from pathlib import Path

from .common import check_path, read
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


def load_run_state(run_dir: str | Path) -> dict:
    folder = check_path(Path(run_dir).resolve())
    parts = {k: optional(folder / f"{k}.json") for k in ("state", "profile", "candidates", "references", "report")}
    from .plan import list_plans
    return dict(**parts, patrol=optional(folder / "patrol.json"), plans=list_plans(folder),
                run_dir=str(folder), events=list(deque(event_rows(folder), maxlen=100)))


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
