"""不创建目录的记录查询接口。"""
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
    return dict(**parts, run_dir=str(folder), events=list(deque(event_rows(folder), maxlen=100)))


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
        ready = state.get("stages", {}).get("report", {}).get("status") == "done"
        report = optional(folder / "report.json") if ready else None
        result.append(dict(summary, run_id=folder.name, run_dir=str(folder),
                           simulated=bool((report or state).get("simulated")), has_report=bool(report),
                           counts=(report or {}).get("counts", {})))
    return sorted(result, key=lambda r: (r["created"] or "", r["run_id"]), reverse=True)
