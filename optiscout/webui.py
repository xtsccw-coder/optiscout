"""优化侦察本地只读网页面板：纯标准库 http.server + Edge/Chrome 应用模式窗口。

普通面板只绑 127.0.0.1、只读。桌面进程可单独启用需要会话令牌的 /api/v2 操作。
校验单 Host 头防 DNS 重绑定、严格 CSP、路径沙盒只读运行目录内白名单文本文件；
与 records.py 共用报告有效性判定和保选项续跑命令，绝不展示失效旧报告。
"""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import NamedTuple

from . import differential
from .common import ID_RE, ROOT, VERSION, check_path, read as strict_read
from .dependencies import MAX_DETAILS
from .plan import _check_baseline, _check_evidence, _path as _plan_path, _source as _plan_source, _validate as _plan_validate
from .records import improvement_paths, looks_like_path, patrol_state_name, record_root, run_mode_args
from .privacy import redact, safe_data, valid_url
from .records import _quote_arg, build_resume_cmd, extract_resume_options, load_run_state, optional, report_is_ready
from .report import attach_improvements, build_report_data
from .scout import has_assessment
from .winutil import expand

APP_ID = "optiscout-panel"
DEFAULT_PORT = 8772
STATIC = Path(__file__).resolve().parent / "static"
STATIC_FILES = {
    "index.html": "text/html",
    "app.js": "text/javascript",
    "desktop.js": "text/javascript",
    "heat.js": "text/javascript",
    "style.css": "text/css",
    "icon.svg": "image/svg+xml",
}
TEXT_SUFFIXES = {".md", ".txt", ".json", ".jsonl", ".log"}
MAX_FILE = 1_000_000
SAFE_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
STAMP_FILES = (
    "state.json",
    "events.jsonl",
    "report.json",
    "references.json",
    "candidates.json",
    "profile.json",
    "queries.json",
    "patrol.json",
    "patrol_checkpoint.json",
    "plan_approvals.json",
    "log.txt",
    "report.md",
    "patrol.md",
    "plans",
)
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; connect-src 'self'; base-uri 'none'; "
    "frame-ancestors 'none'; form-action 'none'"
)

HANDOFF_GRACE = 20
IDLE_EXIT = 180
WAKE_GRACE = 30


def _say(text: str) -> None:
    try:
        print(text, flush=True)
    except (AttributeError, OSError, ValueError):
        pass


def _obj(value) -> dict:
    return value if isinstance(value, dict) else {}


def _arr(value) -> list:
    return value if isinstance(value, list) else []


def _int(value, default: int = 0) -> int:
    if type(value) is int:
        return value
    if isinstance(value, float) and value == int(value):
        return int(value)
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        try:
            return int(value.strip())
        except ValueError:
            return default
    return default


def panel_profile(cfg: dict | None = None) -> Path:
    base = (cfg or {}).get("runtime_dir") or "~/.optiscout"
    return check_path(Path(expand(base)).resolve()) / "panel-window"


def _safe_json(path: Path) -> dict | None:
    try:
        resolved = check_path(path.resolve())
        if path.is_symlink() or path.is_junction() or not resolved.is_file():
            return None
        data = json.loads(resolved.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _exists_rel(folder: Path, rel: str | None) -> str | None:
    if not rel or "\0" in rel or Path(rel).anchor:
        return None
    root = check_path(folder.resolve())
    try:
        target = check_path((root / rel).resolve())
        target.relative_to(root)
    except ValueError:
        return None
    if target.is_symlink() or target.is_junction() or not target.is_file():
        return None
    return target.relative_to(root).as_posix()


def _derive_status(state: dict) -> str:
    raw = state.get("status")
    if isinstance(raw, str) and raw in ("running", "done", "partial", "failed", "cancelled"):
        return raw
    stages = _obj(state.get("stages"))
    vals = [_obj(v).get("status") for v in stages.values()]
    if "running" in vals:
        return "running"
    if "partial" in vals:
        return "partial"
    if "failed" in vals:
        return "failed"
    if report_is_ready(state) or _obj(stages.get("patrol")).get("status") == "done":
        return "done"
    return "idle"


def _derive_stage(state: dict) -> str:
    cur = state.get("current_stage")
    if isinstance(cur, str) and cur:
        return cur
    stages = _obj(state.get("stages"))
    for name in ("report", "scout", "scan", "patrol"):
        if name in stages:
            return name
    return ""


def _normalize_ref(ref: dict) -> dict:
    explicit_unsafe = ref.get("link_safe") is False
    status = str(ref.get("status") or "unverified")
    url = ref.get("url")
    link_safe = bool((not explicit_unsafe) and status == "verified" and valid_url(url))
    return dict(ref, status=status, link_safe=link_safe)


_MD_PLAN_CMD_RE = re.compile(r"`optiscout plan [^\n`]+? --only ([A-Za-z0-9][A-Za-z0-9_-]{0,63})`")


def _normalize_report_links(report: dict, state: dict, folder: Path | None = None) -> dict:
    report = dict(report)
    report["simulated"] = bool(report.get("simulated") or state.get("simulated"))
    st = _obj(state)
    state_schema_ok = type(st.get("schema_version")) is int and st.get("schema_version") == VERSION
    can_plan_run = (
        folder is not None
        and state_schema_ok
        and st.get("status") == "done"
        and not st.get("incomplete")
        and not st.get("tamper_warning")
    )
    q_folder = _quote_arg(str(folder)) if folder is not None else ""
    for list_key in ("items", "top3"):
        rows = []
        for item in _arr(report.get(list_key)):
            if not isinstance(item, dict):
                continue
            row = dict(item)
            row["refs"] = [_normalize_ref(r) for r in _arr(item.get("refs")) if isinstance(r, dict)]
            cid = str(row.get("id") or "")
            if can_plan_run and ID_RE.fullmatch(cid) and row.get("status") == "verified" and row.get("verdict") != "no_action":
                row["next_cmd"] = f"optiscout plan {q_folder} --only {cid}"
            elif folder is not None:
                row["next_cmd"] = ""
            rows.append(row)
        report[list_key] = rows
    # R2-M4：不可行动集合（rejected / unverified）一律清空旧命令，绝不保留过时路径
    for list_key in ("rejected", "unverified"):
        if list_key in report:
            cleaned = []
            for item in _arr(report.get(list_key)):
                if not isinstance(item, dict):
                    continue
                row = dict(item)
                if isinstance(row.get("refs"), list):
                    row["refs"] = [_normalize_ref(r) for r in row["refs"] if isinstance(r, dict)]
                if folder is not None and "next_cmd" in row:
                    row["next_cmd"] = ""
                cleaned.append(row)
            report[list_key] = cleaned
    if folder is not None and isinstance(report.get("markdown"), str):
        cmd_by_id = {
            row["id"]: row.get("next_cmd", "")
            for row in report["items"]
            if isinstance(row, dict) and isinstance(row.get("id"), str)
        }

        def _rewrite_md_cmd(match: re.Match) -> str:
            cmd = cmd_by_id.get(match.group(1), "")
            return f"`{cmd}`" if cmd else "（当前状态不可定方案）"

        report["markdown"] = _MD_PLAN_CMD_RE.sub(_rewrite_md_cmd, report["markdown"])
    report["adopt_libraries"] = [
        _normalize_ref(r) for r in _arr(report.get("adopt_libraries")) if isinstance(r, dict)
    ]
    report["competitors"] = [
        _normalize_ref(r) for r in _arr(report.get("competitors")) if isinstance(r, dict)
    ]
    return report


def _resolve_report(folder: Path, bundle: dict) -> dict | None:
    """严格与 records.report_is_ready 对齐：report 阶段未完成绝不展示失效旧报告或动态拼装报告。"""
    state = bundle.get("state")
    if not report_is_ready(state):
        return None
    report = bundle.get("report")
    if isinstance(report, dict) and isinstance(report.get("items"), list) and "top3" in report:
        if not any(isinstance(row, dict) and row.get("status") == "verified"
                   and row.get("verdict") != "no_action" and not has_assessment(row)
                   for row in [*report["items"], *_arr(report.get("top3"))]):
            return _normalize_report_links(report, state, folder)
    # 旧版报告可能只含 Markdown 或仍在推荐占位答案。只读重建，不覆盖磁盘原件。
    if not isinstance(report, dict):
        return None
    profile = bundle.get("profile")
    candidates = bundle.get("candidates")
    if not isinstance(profile, dict) or not isinstance(candidates, dict):
        return None
    stages = _obj(state.get("stages"))
    scout_done = _obj(stages.get("scout")).get("status") == "done"
    refs = bundle.get("references") if (scout_done and isinstance(bundle.get("references"), dict)) else {}
    if scout_done and refs.get("reference_set") != candidates.get("reference_set"):
        return None
    refs = dict(refs)
    refs["simulated"] = bool(refs.get("simulated") or state.get("simulated") or report.get("simulated"))
    items = _arr(candidates.get("candidates")) + _arr(candidates.get("feature_gaps"))
    queries_doc = optional(folder / "queries.json") if scout_done else None
    queries = _arr(_obj(queries_doc).get("queries"))
    try:
        built = build_report_data(profile, items, refs, queries, run_dir=folder)
        if bundle.get("improvements") or built.get("improvements"):
            attach_improvements(built, folder, rows=bundle.get("improvements", []))
        return _normalize_report_links(built, state, folder)
    except Exception:
        return None


_NO_CHANGE_RE = re.compile(r"无变化|没有变化|暂无变化|no\s+changes?", re.IGNORECASE)


def _scrub_incomplete(value: str) -> str:
    return _NO_CHANGE_RE.sub("尚未查完，结果待核实", value)


def _build_patrol_cmd(state: dict, folder: Path, target: str) -> str:
    """S2：由已有运行生成新巡逻命令时，严格保留原运行的 offline/dry_run/config，绝不静默升级真执行。"""
    if not target:
        return ""
    opts = extract_resume_options(state, folder=folder)
    parts = ["optiscout", "patrol", _quote_arg(target)]
    parts.extend(run_mode_args(opts))
    return " ".join(parts)


def _dependency_view(raw):
    if not isinstance(raw, dict) or not isinstance(raw.get("items"), list):
        return None
    counts = ("added", "removed", "updated", "omitted", "uncompared_locks", "uncompared_manifests")
    result = {k: raw[k] if type(raw.get(k)) is int and raw[k] >= 0 else 0 for k in counts}
    result["items"] = [{k: v for k, v in row.items() if k in ("file", "group", "before", "after")
                        and isinstance(v, str)} for row in raw["items"][:MAX_DETAILS] if isinstance(row, dict)]
    return result


def _project_patrol_path(root: Path, project_key: str | None, state: dict) -> Path | None:
    if isinstance(project_key, str) and SAFE_KEY_RE.fullmatch(project_key):
        try:
            proj_dir = check_path((root / "_projects" / project_key).resolve())
            proj_dir.relative_to(root.resolve())
            return proj_dir / patrol_state_name(state)
        except (ValueError, OSError):
            pass
    return None


def _load_patrol(root: Path, folder: Path, project_key: str | None, state: dict | None = None) -> dict:
    st = _obj(state)
    patrol_doc = _safe_json(folder / "patrol.json")
    path = _project_patrol_path(root, project_key, st)
    proj_state = _safe_json(path) if path else None
    is_patrol_kind = st.get("kind") == "patrol"
    derived_status = _derive_status(st) if st else "idle"
    raw_state_status = st.get("status")
    is_dry = bool(st.get("dry"))
    # R2-M3：校验 patrol.json 关键字段结构与类型，拒绝将 {}、changes 非列表、或 done+incomplete 矛盾态误判为正常完成
    patrol_struct_ok = (
        isinstance(patrol_doc, dict)
        and isinstance(patrol_doc.get("incomplete"), bool)
        and isinstance(patrol_doc.get("changes"), list)
        and isinstance(patrol_doc.get("summary"), str)
        and bool(patrol_doc["summary"].strip())
    )
    contradictory_done_incomplete = (
        is_patrol_kind
        and raw_state_status == "done"
        and (
            bool(st.get("incomplete"))
            or (isinstance(patrol_doc, dict) and patrol_doc.get("incomplete") is True)
        )
    )
    patrol_corrupt = (
        is_patrol_kind
        and (
            (derived_status == "done" and not patrol_struct_ok)
            or contradictory_done_incomplete
        )
    )
    if is_patrol_kind and derived_status == "running":
        patrol_state = "running"
    elif patrol_corrupt:
        patrol_state = "corrupt"
    elif (
        (isinstance(patrol_doc, dict) and patrol_doc.get("incomplete") is True)
        or (is_patrol_kind and (bool(st.get("incomplete")) or derived_status in ("partial", "failed")))
    ):
        patrol_state = "incomplete"
    elif is_patrol_kind and is_dry:
        patrol_state = "dry"
    elif patrol_doc is not None or proj_state is not None or is_patrol_kind:
        patrol_state = "done"
    else:
        patrol_state = "none"

    incomplete = patrol_state == "incomplete" or contradictory_done_incomplete
    has_tamper = bool(st.get("tamper_warning"))
    state_schema_ok = type(st.get("schema_version")) is int and st.get("schema_version") == VERSION
    patrol_schema_ok = (
        isinstance(patrol_doc, dict)
        and type(patrol_doc.get("schema_version")) is int
        and patrol_doc.get("schema_version") == VERSION
    )
    # R2-M2：操作资格强检原始 state.status == "done"、schema_version == 1 与非矛盾态
    patrol_done = (
        is_patrol_kind
        and patrol_state == "done"
        and raw_state_status == "done"
        and state_schema_ok
        and patrol_schema_ok
        and patrol_struct_ok
        and not is_dry
        and not has_tamper
        and not st.get("incomplete")
        and _obj(_obj(st.get("stages")).get("patrol")).get("status") == "done"
        and patrol_doc.get("incomplete") is False
    )
    q_folder = _quote_arg(str(folder))
    raw_pc = _obj((patrol_doc or {}).get("project_changes"))
    changes = []
    if patrol_doc and isinstance(patrol_doc.get("changes"), list):
        for row in patrol_doc["changes"]:
            if not isinstance(row, dict):
                continue
            raw_ref = row.get("ref")
            ref = _normalize_ref(raw_ref) if isinstance(raw_ref, dict) else None
            cid = str(row.get("id") or "")
            cid_ok = bool(cid and ID_RE.fullmatch(cid))
            raw_decision = row.get("decision")
            decision = raw_decision if raw_decision in ("act", "watch", "ignore") else "watch"
            dismissed = bool(row.get("dismissed"))
            ref_uid = str(row.get("ref_uid") or "")
            # R2-M2：严格校验原始 decision、原始 candidate/card 字典及原始 card.refs 列表类型（不把 None 吞成 []）
            ref_ok = (
                (ref is not None and bool(ref["link_safe"]))
                if ref_uid != "local"
                else (raw_ref is None or (ref is not None and bool(ref["link_safe"])))
            )
            cand = row.get("candidate")
            card = row.get("card")
            cand_ok = (
                isinstance(cand, dict)
                and cand.get("id") == row.get("candidate_id")
                and cand.get("stable_key") == row.get("candidate_key")
                and cand.get("status") == "verified"
                and cand.get("lifecycle_status", "open") == "open"
                and not cand.get("secret_type")
            )
            raw_card_refs = card.get("refs", []) if isinstance(card, dict) else None
            card_ok = (
                isinstance(card, dict)
                and isinstance(cand, dict)
                and card.get("id") == cand.get("id")
                and card.get("status") == "verified"
                and isinstance(raw_card_refs, list)
                and all(isinstance(r, dict) and _normalize_ref(r)["link_safe"] for r in raw_card_refs)
            )
            can_plan = (
                patrol_done
                and not dismissed
                and raw_decision in ("act", "watch")
                and row.get("status") == "verified"
                and cid_ok
                and ref_ok
                and cand_ok
                and card_ok
            )
            can_dismiss = patrol_done and not dismissed and cid_ok
            # M2 + L4：始终基于当前运行目录与已校验编号重建命令，避免复制目录指向旧路径及字面量 <理由>
            next_cmd = f"optiscout plan {q_folder} --from-patrol {cid}" if can_plan else ""
            dismiss_cmd = f'optiscout dismiss {cid} "暂不需要" --run-dir {q_folder}' if can_dismiss else ""
            title = str(row.get("title") or "未命名变化")
            summary = str(row.get("summary") or "")
            problem = str(row.get("problem") or "")
            expected_gain = str(row.get("expected_gain") or "")
            cost = str(row.get("cost") or "")
            if incomplete:
                title = _scrub_incomplete(title)
                summary = _scrub_incomplete(summary)
                problem = _scrub_incomplete(problem)
                expected_gain = _scrub_incomplete(expected_gain)
                cost = _scrub_incomplete(cost)
            changes.append({
                "id": cid,
                "decision": decision,
                "change_type": str(row.get("change_type") or ""),
                "candidate_id": str(row.get("candidate_id") or ""),
                "title": title,
                "summary": summary,
                "problem": problem,
                "expected_gain": expected_gain,
                "cost": cost,
                "key_new_value": str(row.get("key_new_value") or ""),
                "previous_version": str(row.get("previous_version") or ""),
                "previous_license": str(row.get("previous_license") or ""),
                "manifests": [str(x) for x in _arr(row.get("manifests"))[:24]],
                # 同轮变化在项目区展示一次，之前积压的变化随卡片保留。
                "dependency_delta": (_dependency_view(row.get("dependency_delta"))
                                     if row.get("dependency_delta") != raw_pc.get("dependency_delta") else None),
                "readme_changed": bool(row.get("readme_changed")),
                "ref_uid": ref_uid,
                "ref": ref,
                "dismissed": dismissed,
                "dismiss_reason": str(row.get("dismiss_reason") or ""),
                "next_cmd": next_cmd,
                "dismiss_cmd": dismiss_cmd,
            })
    raw_added = _arr(raw_pc.get("added"))
    raw_modified = _arr(raw_pc.get("modified"))
    raw_deleted = _arr(raw_pc.get("deleted"))
    project_changes = {
        "head_changed": bool(raw_pc.get("head_changed")),
        "deps_changed": bool(raw_pc.get("deps_changed")),
        "dependency_delta": _dependency_view(raw_pc.get("dependency_delta")),
        "added": [str(x) for x in raw_added[:20]],
        "modified": [str(x) for x in raw_modified[:20]],
        "deleted": [str(x) for x in raw_deleted[:20]],
        "added_count": len(raw_added),
        "modified_count": len(raw_modified),
        "deleted_count": len(raw_deleted),
    }
    raw_summary = str((patrol_doc or {}).get("summary") or "")
    if contradictory_done_incomplete:
        raw_summary = "状态异常：运行已标记完成，但巡逻记录仍未查完，不能续跑该目录，请另建运行目录重新巡逻。"
    elif incomplete:
        raw_summary = _scrub_incomplete(raw_summary) or "巡逻尚未查完，基线未推进，结果待核实。"
    elif patrol_corrupt:
        raw_summary = "巡逻记录文件 patrol.json 缺失、字段结构异常或已损坏，无法读取结果。"
    return {
        "available": patrol_state != "none",
        "is_patrol_run": bool(patrol_doc or is_patrol_kind),
        "patrol_state": patrol_state,
        "patrol_corrupt": patrol_corrupt,
        "baseline_run": str((patrol_doc or proj_state or {}).get("baseline_run") or ""),
        "is_initial_baseline": bool((patrol_doc or {}).get("is_initial_baseline")) and not is_dry,
        "incomplete": incomplete,
        "last_tracked": (proj_state or {}).get("last_tracked"),
        "last_wide_search": (proj_state or {}).get("last_wide_search"),
        "changes": changes,
        "pending_count": _int((patrol_doc or {}).get("pending_count")),
        "project_changes": project_changes,
        "budget": _obj((patrol_doc or {}).get("budget")),
        "readme_signals": [str(x) for x in _arr((patrol_doc or {}).get("readme_signals"))],
        "summary": raw_summary,
        "patrol_md": _exists_rel(folder, "patrol.md"),
    }


def _can_approve_plan_doc(folder: Path, st: dict, doc: dict, *, baseline_checked=False) -> bool:
    """R2-M1：纯只读复用 common.read、plan._validate 与 plan._source，严格核查版本、必填键与目标文件可读性。"""
    try:
        state = strict_read(folder / "state.json")
        if state.get("tamper_warning") or state.get("status") != "done" or state.get("incomplete"):
            return False
        for req_key in ("patrol_change_id", "candidate_id", "refs", "license_conclusion", "prohibitions"):
            if req_key not in doc:
                return False
        target = state.get("target")
        if not isinstance(target, str) or not target.strip():
            return False
        root = check_path(Path(target).resolve())
        if not root.is_dir():
            return False
        _plan_validate(doc, root)
        patrol_cid = doc["patrol_change_id"]
        only_cid = None if patrol_cid else doc["candidate_id"]
        candidate, _, _, refs = _plan_source(folder, state, only_cid, patrol_cid)
        if doc["refs"] != refs:
            return False
        if any(r.get("license_level") == "danger" for r in refs):
            lc = str(doc["license_conclusion"])
            prohibs = " ".join(doc["prohibitions"])
            if "只借思路，禁止照抄" not in lc or "只借思路，禁止照抄" not in prohibs:
                return False
        if not baseline_checked:
            _check_baseline(root, doc, folder / doc["md_file"])
            _check_evidence(folder, root, candidate)
        return True
    except (ValueError, KeyError, OSError, TypeError, AttributeError):
        return False


def _load_plans(folder: Path, evaluated_plans=None, state: dict | None = None) -> list[dict]:
    plans_dir = folder / "plans"
    approvals_path = folder / "plan_approvals.json"
    try:
        if (
            not plans_dir.is_dir()
            or plans_dir.is_symlink()
            or plans_dir.is_junction()
            or approvals_path.is_symlink()
            or approvals_path.is_junction()
        ):
            return []
    except OSError:
        return []
    st = _obj(state)
    eval_by_id: dict[str, dict] = {}
    for entry in _arr(evaluated_plans):
        if isinstance(entry, dict) and isinstance(entry.get("id"), str) and entry["id"]:
            eval_by_id[entry["id"]] = entry
    ledger_ok = True
    try:
        if approvals_path.exists():
            ledger_doc = strict_read(approvals_path)
            ledger_ok = isinstance(ledger_doc.get("approvals"), dict)
    except (OSError, ValueError):
        ledger_ok = False
    has_tamper = bool(st.get("tamper_warning"))
    run_done = st.get("status") == "done" and not st.get("incomplete")
    q_folder = _quote_arg(str(folder))
    out = []
    try:
        plan_paths = sorted(plans_dir.glob("*.json"))
    except OSError:
        return []
    for path in plan_paths:
        raw_doc = _safe_json(path)
        try:
            strict_read(path)
            doc_schema_ok = True
        except (OSError, ValueError):
            doc_schema_ok = False
        ev = eval_by_id.get(path.stem)
        if not raw_doc and not ev:
            continue
        doc_valid = isinstance(raw_doc, dict)
        doc = raw_doc if doc_valid else {}
        pid = str(doc.get("id") or path.stem)
        if ev is None:
            ev = eval_by_id.get(pid)
        expected_md = f"plans/{path.stem}.md"
        md_path = path.with_suffix(".md")
        md_stat_err = False
        try:
            md_is_link = md_path.is_symlink() or md_path.is_junction()
            md_exists = (not md_is_link) and md_path.is_file()
        except OSError:
            md_is_link = False
            md_exists = False
            md_stat_err = True
        md_readable = False
        if md_exists:
            try:
                with md_path.open("rb") as stream:
                    stream.read(1)
                md_readable = True
            except OSError:
                md_readable = False
        md_rel = _exists_rel(folder, str(doc.get("md_file") or expected_md)) if (md_exists and md_readable) else None
        refs = [_normalize_ref(ref) for ref in _arr(doc.get("refs")) if isinstance(ref, dict)]
        raw_status = str(doc.get("status") or "pending")
        eff = str(ev.get("effective_status") or raw_status) if isinstance(ev, dict) else ("stale" if not doc_schema_ok or not ledger_ok else raw_status)
        if eff not in ("pending", "draft", "approved", "rejected", "stale"):
            eff = "stale"
        if not doc_schema_ok or not ledger_ok or md_stat_err or (md_exists and not md_readable):
            eff = "stale"
        approval = _obj(doc.get("approval"))
        ev_reason = str(ev.get("stale_reason") or "") if isinstance(ev, dict) else str(doc.get("stale_reason") or "")
        if eff == "stale" and not ev_reason:
            if not ledger_ok:
                ev_reason = "审批账本格式或版本无效，无法读取审批记录"
            elif md_stat_err or (md_exists and not md_readable):
                ev_reason = "计划任务书无法读取，请检查文件权限"
            else:
                ev_reason = "计划文件格式或版本无效，无法审批"
        stale_reason = ev_reason if eff == "stale" else ""
        reject_reason = (str(approval.get("reason") or "") or ev_reason) if eff == "rejected" else ""
        decided_at = str(approval.get("decided_at") or "") if eff in ("approved", "rejected") else ""
        pid_ok = bool(ID_RE.fullmatch(pid)) and pid == path.stem
        md_field_ok = doc.get("md_file") == expected_md
        base_fields_ok = ("baseline_head" in doc) and ("baseline_files_digest" in doc)
        md_reject_ok = (not md_stat_err) and ((not md_exists) or md_readable)
        # R2-M1：分别精确计算驳回与批准资格，严禁给版本不符/坏账本/无读权限/缺必填键/缺目标目录/已驳回来源生成必败命令
        can_reject = (
            doc_schema_ok
            and ledger_ok
            and pid_ok
            and md_field_ok
            and not md_is_link
            and md_reject_ok
            and base_fields_ok
            and _derive_status(st) != "running"
        )
        can_approve = (
            can_reject
            and bool(md_rel)
            and not has_tamper
            and run_done
            and _can_approve_plan_doc(folder, st, doc, baseline_checked=bool(
                ev and eff in ("approved", "pending") and ev.get("content_digest") == doc.get("content_digest")))
        )
        spec = _obj(doc.get("comparison"))
        comparison_note = differential.note(spec) if {"count", "module", "function"} <= spec.keys() else ""
        out.append({
            "id": pid,
            "title": str(doc.get("title") or pid),
            "status": eff,
            "effective_status": eff,
            "raw_status": raw_status,
            "source_kind": str(doc.get("source_kind") or ""),
            "candidate_id": str(doc.get("candidate_id") or ""),
            "patrol_change_id": str(doc.get("patrol_change_id") or ""),
            "goal": str(doc.get("goal") or ""),
            "files": [str(x) for x in _arr(doc.get("files"))],
            "allowed_scope": [str(x) for x in _arr(doc.get("allowed_scope"))],
            "refs": refs,
            "license_conclusion": str(doc.get("license_conclusion") or ""),
            "problem": str(doc.get("problem") or ""),
            "expected_gain": str(doc.get("expected_gain") or ""),
            "cost": str(doc.get("cost") or ""),
            "verify_commands": [str(x) for x in _arr(doc.get("verify_commands"))],
            "metric": _obj(doc.get("metric")),
            "measurement_note": str(doc.get("measurement_note") or ""),
            "comparison": spec,
            "comparison_note": comparison_note,
            "command_notes": _obj(doc.get("command_notes")),
            "allow_delete": [str(x) for x in _arr(doc.get("allow_delete"))],
            "manual_acceptance": [str(x) for x in _arr(doc.get("manual_acceptance"))],
            "prohibitions": [str(x) for x in _arr(doc.get("prohibitions"))],
            "stop_conditions": [str(x) for x in _arr(doc.get("stop_conditions"))],
            "baseline_head": doc.get("baseline_head"),
            "content_digest": str(doc.get("content_digest") or ""),
            "created": str(doc.get("created") or ""),
            "decided_at": decided_at,
            "reject_reason": reject_reason,
            "stale_reason": stale_reason,
            "md_file": md_rel,
            "can_approve": can_approve,
            "can_reject": can_reject,
            "approve_cmd": f"optiscout approve {pid} --run-dir {q_folder}" if can_approve else "",
            "reject_cmd": f'optiscout reject {pid} "需要调整" --run-dir {q_folder}' if can_reject else "",
        })
    return out


TARGET_STAMP_FILE_LIMIT = 200


def _file_stamp(path: Path):
    # 编辑器和记录写入器可能用同尺寸、同时间的文件原子替换旧文件。
    st = path.stat()
    return st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size


class _SummaryKey(NamedTuple):
    folder: Path
    state: tuple
    report: tuple | None
    plans_count: int


def _summary_key(folder: Path) -> _SummaryKey:
    """列表只展示状态、报告摘要和方案数量，不应逐个扫描执行日志和试改目录。"""
    state = _file_stamp(folder / "state.json")
    try:
        report = _file_stamp(folder / "report.json")
    except FileNotFoundError:
        report = None
    plans = folder / "plans"
    count = 0
    if plans.is_dir() and not plans.is_symlink() and not plans.is_junction():
        count = sum(1 for _ in plans.glob("*.json"))
    return _SummaryKey(folder, state, report, count)


def _target_plan_stamp(st: dict, plan_jsons: list[Path]) -> str | None:
    """R2-S1 + R2-L1：零子进程只读感知目标文件与 .git 变更；超文件上限时返回 None 取消 unchanged 短路，异常全捕获绝不返 500。"""
    target = st.get("target")
    if not isinstance(target, str) or not target.strip():
        return "-"
    try:
        root = check_path(Path(target).resolve())
        if not root.is_dir():
            return "missing"
    except (OSError, ValueError):
        return "missing"
    rel_files: set[str] = set()
    for p in plan_jsons:
        doc = _safe_json(p)
        if doc:
            evidence_files = [loc.rpartition(":")[0] for loc in _arr(doc.get("locations")) if isinstance(loc, str)]
            for f in [*_arr(doc.get("files")), *evidence_files, *_obj(doc.get("example_sources"))]:
                if isinstance(f, str) and f.strip():
                    rel_files.add(f)
                    if len(rel_files) > TARGET_STAMP_FILE_LIMIT:
                        return None
    tokens: list[str] = []
    for rel in sorted(rel_files):
        try:
            fp = _plan_path(root, rel)
            tokens.append(f"{rel}:{_file_stamp(fp)}")
        except (OSError, ValueError):
            tokens.append(f"{rel}:-")
    git_dir = root / ".git"
    try:
        if git_dir.is_dir() and not git_dir.is_symlink() and not git_dir.is_junction():
            head_file = git_dir / "HEAD"
            if head_file.is_symlink() or head_file.is_junction():
                raise OSError("symlink")
            tokens.append(f"HEAD:{_file_stamp(head_file)}")
            head_txt = head_file.read_text("utf-8", errors="ignore").strip()
            if head_txt.startswith("ref:"):
                ref_rel = head_txt[4:].strip()
                ref_path = check_path((git_dir / ref_rel).resolve())
                if ref_path.is_relative_to(git_dir.resolve()) and not ref_path.is_symlink() and not ref_path.is_junction():
                    tokens.append(f"REF:{_file_stamp(ref_path)}")
            packed = git_dir / "packed-refs"
            if packed.is_file() and not packed.is_symlink() and not packed.is_junction():
                tokens.append(f"PKD:{_file_stamp(packed)}")
    except (OSError, ValueError):
        tokens.append("GIT:err")
    return hashlib.sha256("|".join(tokens).encode("utf-8")).hexdigest()[:16] if tokens else "-"


def run_stamp(folder: Path, *, include_target: bool = False, root: Path | None = None) -> str:
    parts = []
    for name in STAMP_FILES:
        try:
            parts.append(_file_stamp(folder / name))
        except OSError:
            parts.append("-")
    plans_dir = folder / "plans"
    plan_jsons: list[Path] = []
    try:
        if plans_dir.is_dir() and not plans_dir.is_symlink() and not plans_dir.is_junction():
            files = sorted((p for p in plans_dir.iterdir() if p.is_file()), key=lambda p: p.name)
            parts.append([(p.name, _file_stamp(p)) for p in files])
            plan_jsons = [p for p in files if p.suffix.lower() == ".json"]
    except OSError:
        parts.append("-")
    try:
        parts.extend((p.parent.name, _file_stamp(p)) for p in improvement_paths(folder))
    except OSError:
        parts.append("-")
    state = _safe_json(folder / "state.json") if root is not None or (include_target and plan_jsons) else None
    if root is not None and state:
        # 同一项目的新巡逻会更新旧记录详情里的跟踪时间，但不会改动旧运行目录。
        project = state.get("project_key") or (_safe_json(folder / "profile.json") or {}).get("project_key")
        patrol_path = _project_patrol_path(root, project, state)
        if patrol_path:
            try:
                parts.append(_file_stamp(patrol_path))
            except OSError:
                parts.append("-")
    if include_target and plan_jsons:
        target_tok = _target_plan_stamp(state or {}, plan_jsons)
        if target_tok is None:
            return ""
        parts.append(target_tok)
    return hashlib.sha256(json.dumps(parts).encode("ascii")).hexdigest()


def run_summary(folder: Path, state: dict, report: dict | None, *, run_id: str | None = None, plans_count: int = 0) -> dict:
    target = str(state.get("target") or "")
    proj_name = str(state.get("project_name") or (Path(target).name if target else folder.name))
    counts = _obj((report or {}).get("counts"))
    top3 = _arr((report or {}).get("top3"))
    adopt = _arr((report or {}).get("adopt_libraries"))
    adopt_ids = {r.get("id") for r in adopt if isinstance(r, dict) and isinstance(r.get("id"), str) and r.get("id")}
    items = _arr((report or {}).get("items"))
    if items:
        adopt_ids.intersection_update(row.get("id") for row in items if isinstance(row, dict)
                                      and row.get("status") == "verified" and has_assessment(row))
    return {
        "id": run_id or folder.name,
        "run_dir": str(folder),
        "kind": str(state.get("kind") or "run"),
        "project_key": str(state.get("project_key") or proj_name),
        "project_name": proj_name,
        "target": target,
        "created": str(state.get("created") or ""),
        "updated": str(state.get("updated") or ""),
        "finished": str(state.get("finished") or ""),
        "status": _derive_status(state),
        "current_stage": _derive_stage(state),
        "progress": _obj(state.get("progress")),
        "simulated": bool(state.get("simulated") or (report or {}).get("simulated")),
        "dry": bool(state.get("dry")),
        "tamper_warning": bool(state.get("tamper_warning")),
        "has_report": bool(report),
        "top3_count": len(top3),
        "replace_count": len(adopt_ids) if items or adopt else _int(counts.get("replace_with_library")),
        "total_count": _int(counts.get("total")),
        "verified_count": _int(counts.get("verified")),
        "plans_count": _int(plans_count),
    }


def run_view(cfg: dict, folder: Path, *, run_id: str | None = None) -> dict:
    root = record_root(cfg)
    stamp = run_stamp(folder, include_target=True, root=root)
    bundle = load_run_state(folder)
    state = bundle.get("state")
    if not isinstance(state, dict):
        raise ValueError("state.json 缺失或格式无效")
    report = _resolve_report(folder, bundle)
    project_key = state.get("project_key") or _obj(bundle.get("profile")).get("project_key")
    patrol = _load_patrol(root, folder, project_key, state)
    plans = _load_plans(folder, bundle.get("plans"), state)
    changes = [dict(row) for row in bundle.get("improvements", [])]
    started = {row["plan_id"] for row in changes}
    for row in changes:
        pid = row.get("plan_id")
        row["evidence_file"] = (
            _exists_rel(folder, f"improve/{pid}/evidence.md")
            if isinstance(pid, str) and ID_RE.fullmatch(pid)
            else None
        )
        row["failed_log"] = None
        if row["evidence_file"] and row.get("status") in ("failed", "partial"):
            for check in reversed(_arr(row.get("checks"))):
                output = _obj(check).get("output")
                if (_obj(check).get("ok") is False and isinstance(output, str)
                        and re.fullmatch(r"check-[0-9]{3,}\.txt", output)):
                    rel = f"improve/{pid}/{output}"
                    if _exists_rel(folder, rel) == rel:
                        row["failed_log"] = rel
                        break
    for plan in plans:
        pid = plan["id"]
        ready = (plan["effective_status"] == "approved" and bool(plan.get("baseline_head"))
                 and pid not in started and not (folder / "improve" / pid).exists()
                 and not state.get("tamper_warning"))
        plan["improve_cmd"] = f"optiscout improve {_quote_arg(folder)} {pid}" if ready else ""
    summary = run_summary(folder, state, report, run_id=run_id, plans_count=len(plans))
    target = summary["target"]
    # R2-M3：已完成巡逻（含 done+incomplete 矛盾态）禁止返回 --run-dir 续跑命令（后端 patrol.py:548 会直接拒绝）
    if summary["kind"] == "patrol" and state.get("status") == "done":
        resume_cmd = ""
    else:
        resume_cmd = build_resume_cmd(
            state,
            command="patrol" if summary["kind"] == "patrol" else "run",
            target=target or None,
            run_dir=folder,
        ) or f'optiscout run "{folder}"'
    err_obj = state.get("error")
    if isinstance(err_obj, dict) and (summary["status"] == "partial" or patrol.get("incomplete")):
        err_obj = dict(err_obj)
        if isinstance(err_obj.get("message"), str):
            err_obj["message"] = _scrub_incomplete(err_obj["message"])
    files = {
        "report_md": _exists_rel(folder, "report.md") if report is not None else None,
        "patrol_md": _exists_rel(folder, "patrol.md"),
        "patrol_json": _exists_rel(folder, "patrol.json"),
        "patrol_checkpoint_json": _exists_rel(folder, "patrol_checkpoint.json"),
        "plan_approvals_json": _exists_rel(folder, "plan_approvals.json"),
        "log_txt": _exists_rel(folder, "log.txt"),
        "events_jsonl": _exists_rel(folder, "events.jsonl"),
        "queries_json": _exists_rel(folder, "queries.json"),
        "state_json": _exists_rel(folder, "state.json"),
        "profile_json": _exists_rel(folder, "profile.json"),
        "references_json": _exists_rel(folder, "references.json"),
    }
    return safe_data({
        "app": APP_ID,
        "stamp": stamp,
        **summary,
        "cli": str(ROOT / "optiscout.cmd"),
        "resume_cmd": resume_cmd,
        "patrol_cmd": _build_patrol_cmd(state, folder, target),
        "batch2_ready": {"plan": True, "patrol": True, "approve": True},
        "state": state,
        "stages": _obj(state.get("stages")),
        "tamper_detail": state.get("tamper_warning"),
        "error": err_obj,
        "events": bundle.get("events") or [],
        "profile": bundle.get("profile") or _obj((report or {}).get("profile")),
        "report": report,
        "patrol": patrol,
        "plans": plans,
        "improvements": changes,
        "files": files,
    })


def read_text(folder: Path, rel: str, tail: int = 0) -> dict | None:
    safe_rel = _exists_rel(folder, rel)
    if not safe_rel:
        return None
    path = check_path((folder / safe_rel).resolve())
    if path.suffix.lower() not in TEXT_SUFFIXES:
        return None
    try:
        size = path.stat().st_size
        limit = min(tail, MAX_FILE) if tail > 0 else MAX_FILE
        with path.open("rb") as stream:
            if size > limit:
                stream.seek(size - limit if tail > 0 else 0)
            raw = stream.read(limit)
    except OSError:
        return None
    text = redact(raw.decode("utf-8", "replace"))
    return {
        "path": safe_rel,
        "size": size,
        "truncated": size > limit,
        "from_end": tail > 0,
        "text": text,
    }


def _external_run_id(folder: Path) -> str:
    tag = hashlib.sha256(str(folder.resolve()).encode("utf-8")).hexdigest()[:12]
    return f"ext-{tag}"


def panel_url(port: int, run_id: str = "") -> str:
    base = f"http://127.0.0.1:{port}/"
    return f"{base}#run={urllib.parse.quote(run_id, safe='')}" if run_id else base


class PanelServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, addr, cfg: dict, *, extra_run: Path | None = None, desktop_token=None):
        self.desktop_api = None
        if desktop_token:
            from .desktop_api import DesktopApi
            if addr[0] != "127.0.0.1" or len(desktop_token) < 32:
                raise ValueError("桌面会话必须使用回环地址和随机令牌")
            self.desktop_api = DesktopApi(cfg, desktop_token)
        super().__init__(addr, Handler)
        self.cfg = cfg
        self.extra_run = check_path(extra_run.resolve()) if extra_run is not None else None
        self.extra_run_id = _external_run_id(self.extra_run) if self.extra_run is not None else None
        self.last_hit = time.monotonic()
        self._cache: dict[str, tuple] = {}
        self._lock = threading.Lock()

    def server_close(self):
        if self.desktop_api:
            self.desktop_api.close()
        super().server_close()

    def run_map(self, *, only: str | None = None) -> tuple[dict[str, Path], str | None]:
        out: dict[str, Path] = {}
        warning: str | None = None
        try:
            root = record_root(self.cfg)
            root_ok = root.is_dir()
        except (OSError, ValueError):
            root = None
            root_ok = False
            warning = "无法读取运行记录目录，请检查目录权限或配置"
        if root is not None and root_ok:
            try:
                with os.scandir(root) as entries:
                    for entry in entries:
                        # 只从真实目录名中精确匹配，不把请求参数拼进文件路径。
                        if entry.name == "_projects" or (only is not None and entry.name != only):
                            continue
                        try:
                            if not entry.is_dir(follow_symlinks=False) or entry.is_junction():
                                continue
                            folder = root / entry.name
                            if (folder / "state.json").is_file():
                                out[entry.name] = folder
                        except OSError:
                            continue
            except OSError:
                warning = "无法读取运行记录目录，请检查目录权限"
        if self.extra_run is not None and self.extra_run_id and only in (None, self.extra_run_id):
            try:
                if self.extra_run.is_dir() and (self.extra_run / "state.json").is_file():
                    out[self.extra_run_id] = self.extra_run
            except OSError:
                warning = warning or "无法读取指定的外部运行目录"
        return out, warning

    def runs_payload(self) -> dict:
        runs = []
        mapping, warning = self.run_map()
        skipped = 0
        with self._lock:
            previous = self._cache
        summaries = {}
        for name, folder in sorted(mapping.items(), reverse=True):
            try:
                key = _summary_key(folder)
            except OSError:
                skipped += 1
                continue
            hit = previous.get(name)
            if not hit or hit[0] != key:
                try:
                    state = optional(folder / "state.json")
                    if not state:
                        skipped += 1
                        continue
                    if state.get("kind") == "probe":
                        continue
                    report = optional(folder / "report.json") if report_is_ready(state) else None
                    summary = run_summary(folder, state, report, run_id=name, plans_count=key.plans_count)
                    if key.report and report_is_ready(state) and not report:
                        # 文件仍在但暂时读不到。展示状态，下次再读，不缓存缺失的报告。
                        runs.append(summary)
                        continue
                except Exception:  # noqa: BLE001 - 单条损坏记录不能拖垮列表
                    skipped += 1
                    continue
                hit = (key, summary)
            runs.append(hit[1])
            summaries[name] = hit
        with self._lock:
            self._cache = summaries
        runs.sort(key=lambda r: (r.get("created") or "", r["id"]), reverse=True)
        projects: dict[str, dict] = {}
        for row in runs:
            pk = str(row.get("project_key") or row["project_name"])
            entry = projects.setdefault(pk, {
                "project_key": pk,
                "name": row["project_name"],
                "target": row["target"],
                "run_count": 0,
                "latest_run": row["id"],
                "latest_status": row["status"],
            })
            entry["run_count"] += 1
        payload = {
            "app": APP_ID,
            "record_root": str(record_root(self.cfg)),
            "projects": list(projects.values()),
            "runs": runs,
            "skipped_corrupt": skipped,
        }
        if warning:
            payload["warning"] = warning
        return payload


class Handler(BaseHTTPRequestHandler):
    server: PanelServer
    server_version = APP_ID
    sys_version = ""

    def log_message(self, *args) -> None:
        pass

    def _send(self, code: int, body: bytes, ctype: str, extra_headers: dict[str, str] | None = None) -> None:
        self.send_response(code)
        suffix = "; charset=utf-8" if ctype.startswith(("text/", "application/json")) else ""
        self.send_header("Content-Type", ctype + suffix)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP)
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, obj, code: int = 200) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json")

    def _host_ok(self) -> bool:
        hosts = self.headers.get_all("Host") or []
        if len(hosts) != 1:
            return False
        port = self.server.server_address[1]
        host = hosts[0].strip().lower()
        return host in {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"}

    def do_GET(self) -> None:  # noqa: N802
        if not self._host_ok():
            return self._send(403, b"forbidden", "text/plain")
        self.server.last_hit = time.monotonic()
        url = urllib.parse.urlsplit(self.path)
        q = {k: v[-1] for k, v in urllib.parse.parse_qs(url.query).items()}
        path = url.path
        if path.startswith("/api/v2/") and self.server.desktop_api:
            return self._desktop(path)
        try:
            if path in ("/", "/index.html"):
                return self._static("index.html")
            if path.startswith("/static/"):
                return self._static(path[len("/static/"):])
            if path == "/favicon.ico":
                return self._static("icon.svg")
            if path == "/api/ping":
                return self._json({"app": APP_ID, "version": 1, "record_root": str(record_root(self.server.cfg))})
            if path == "/api/runs":
                payload = self.server.runs_payload()
                stamp = hashlib.sha256(json.dumps(payload, ensure_ascii=False).encode("utf-8")).hexdigest()
                if q.get("stamp") == stamp:
                    return self._json({"unchanged": True})
                return self._json(dict(payload, stamp=stamp))
            run_id = q.get("id", "")
            mapping, _ = self.server.run_map(only=run_id)
            folder = mapping.get(run_id)
            if folder is None:
                return self._json({"error": "找不到这条运行记录"}, 404)
            if path == "/api/run":
                if q.get("stamp"):
                    try:
                        if q["stamp"] == run_stamp(folder, include_target=True, root=record_root(self.server.cfg)):
                            return self._json({"unchanged": True})
                    except (OSError, ValueError):
                        pass
                try:
                    return self._json(run_view(self.server.cfg, folder, run_id=run_id))
                except (ValueError, OSError, TypeError, KeyError, AttributeError):
                    return self._json({"error": "该运行记录数据已损坏或正在写入"}, 422)
            if path == "/api/file":
                try:
                    tail = int(q.get("tail", "0") or 0)
                except ValueError:
                    tail = 0
                doc = read_text(folder, q.get("path", ""), tail)
                return self._json(doc) if doc else self._json({"error": "不能读取这个文件"}, 404)
            return self._json({"error": "没有这个接口"}, 404)
        except Exception as exc:  # noqa: BLE001 - 单条损坏不能拖垮服务
            return self._json({"error": f"{type(exc).__name__}: {redact(exc)}"}, 500)

    do_HEAD = do_GET

    def _refuse(self) -> None:
        if not self._host_ok():
            return self._send(403, b"forbidden", "text/plain")
        self._send(405, b"read-only", "text/plain", extra_headers={"Allow": "GET, HEAD"})

    def _desktop(self, path):
        api = self.server.desktop_api
        tokens = self.headers.get_all("X-Optiscout-Session") or []
        origins = self.headers.get_all("Origin") or []
        local = "http://127.0.0.1:" + str(self.server.server_port)
        if (not api or not self._host_ok() or len(tokens) != 1 or not api.authorized(tokens[0])
                or (origins and origins != [local])):
            # Windows can reset the connection before the 403 reaches the client if
            # a small request body is still buffered when the socket closes.
            size = self.headers.get("Content-Length", "")
            if self.command == "POST" and size.isascii() and size.isdigit() and len(size) <= 5 and int(size) <= 65536:
                self.connection.settimeout(2)
                try:
                    self.rfile.read(int(size))
                except OSError:
                    pass
            return self._json({"error": "桌面会话无效"}, 403)
        try:
            body = {}
            if self.command == "POST":
                lengths = self.headers.get_all("Content-Length") or []
                if (self.headers.get("Transfer-Encoding") or len(lengths) != 1 or not lengths[0].isdigit()
                        or self.headers.get_content_type() != "application/json"):
                    return self._json({"error": "请发送 JSON 对象"}, 400)
                size = int(lengths[0])
                if size > 65536:
                    return self._json({"error": "请求过大"}, 413)
                self.connection.settimeout(10)
                body = json.loads(self.rfile.read(size))
            return self._json(api.dispatch(self.command, path, body, tokens[0]))
        except PermissionError:
            return self._json({"error": "授权无效或确认已过期"}, 403)
        except LookupError:
            return self._json({"error": "资源不存在"}, 404)
        except (ValueError, TypeError, RecursionError) as exc:
            return self._json({"error": redact(str(exc))[:300]}, 400)
        except Exception:
            return self._json({"error": "操作未完成，请检查项目和本机配置"}, 500)

    def do_POST(self):
        path = urllib.parse.urlsplit(self.path).path
        if path.startswith("/api/v2/"):
            return self._desktop(path)
        return self._refuse()

    do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _refuse

    def __getattr__(self, name: str):
        if name.startswith("do_"):
            return self._refuse
        raise AttributeError(name)

    def _static(self, name: str) -> None:
        if name not in STATIC_FILES:
            return self._send(404, b"not found", "text/plain")
        self._send(200, (STATIC / name).read_bytes(), STATIC_FILES[name])


# ---------- 浏览器窗口与生命周期 ----------

def find_browser() -> Path | None:
    cands: list[Path] = []
    if os.name == "nt":
        for env in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
            base = os.environ.get(env)
            if base:
                cands += [
                    Path(base) / "Microsoft/Edge/Application/msedge.exe",
                    Path(base) / "Google/Chrome/Application/chrome.exe",
                ]
    elif sys.platform == "darwin":
        cands += [
            Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
            Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
        ]
    else:
        for name in ("microsoft-edge", "google-chrome", "chromium", "chromium-browser"):
            found = shutil.which(name)
            if found:
                cands.append(Path(found))
    return next((c for c in cands if c.is_file()), None)


def open_window(url: str, profile: Path) -> subprocess.Popen | None:
    exe = find_browser()
    if not exe:
        webbrowser.open(url)
        return None
    profile.mkdir(parents=True, exist_ok=True)
    args = [
        str(exe),
        f"--app={url}",
        f"--user-data-dir={profile}",
        "--window-size=1480,940",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-mode",
        "--disable-features=Translate,msEdgeSidebarV2,msUndersideButton",
    ]
    return subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _same_path(a: str | Path, b: str | Path) -> bool:
    try:
        pa, pb = str(Path(a).resolve()), str(Path(b).resolve())
        return pa.casefold() == pb.casefold() if os.name == "nt" else pa == pb
    except OSError:
        return False


def ping(port: int, expected_root: str | Path | None = None) -> bool:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"http://127.0.0.1:{port}/api/ping", timeout=0.8) as resp:
            data = json.loads(resp.read(4096).decode("utf-8"))
    except (OSError, ValueError, http.client.HTTPException):
        return False
    if not isinstance(data, dict) or data.get("app") != APP_ID:
        return False
    if expected_root is not None:
        remote_root = data.get("record_root")
        if not isinstance(remote_root, str) or not _same_path(remote_root, expected_root):
            return False
    return True


def _resolve_initial_run(cfg: dict, initial_run: str | None) -> tuple[str, Path | None]:
    if not initial_run:
        return "", None
    root = record_root(cfg)
    p = Path(initial_run)
    is_path = looks_like_path(initial_run)
    if is_path or p.is_dir():
        if not p.is_dir() or not (p / "state.json").is_file():
            raise ValueError(f"找不到指定的运行目录或缺少 state.json：{initial_run}")
        resolved = check_path(p.resolve())
        if _same_path(resolved.parent, root):
            return resolved.name, None
        # N2：所有位于默认记录目录之外的运行目录一律使用稳定独立编号 ext-<hash>，绝不撞名或漂移
        return _external_run_id(resolved), resolved
    return initial_run, None


def _after_window(srv: PanelServer, closed: float, clock=time.monotonic, wall=time.time, sleep=time.sleep) -> bool:
    """浏览器交接宽限期同样支持休眠唤醒检测：休眠醒来后补给 WAKE_GRACE 时间等待心跳。"""
    deadline = closed + HANDOFF_GRACE
    last_m, last_w = clock(), wall()
    while True:
        if srv.last_hit > closed:
            return True
        now_m, now_w = clock(), wall()
        if now_m - last_m > 20 or now_w - last_w > 20:
            deadline = max(deadline, now_m + WAKE_GRACE)
        last_m, last_w = now_m, now_w
        if now_m >= deadline:
            return srv.last_hit > closed
        sleep(1)


def _idle_exit(srv: PanelServer, seconds: int, clock=time.monotonic, wall=time.time, sleep=time.sleep) -> None:
    last_m, last_w = clock(), wall()
    while True:
        sleep(2)
        m, w = clock(), wall()
        if m - last_m > 20 or w - last_w > 20:
            srv.last_hit = max(srv.last_hit, m - seconds + WAKE_GRACE)
        last_m, last_w = m, w
        if m - srv.last_hit >= seconds:
            return


def serve(cfg: dict, port: int = DEFAULT_PORT, open_mode: str = "window", initial_run: str | None = None) -> int:
    """open_mode：window=独立窗口（关窗即退出）、browser=默认浏览器、none=只开服务。"""
    profile = panel_profile(cfg)
    rec_root = record_root(cfg)
    run_id, extra_run = _resolve_initial_run(cfg, initial_run)
    if open_mode != "none" and extra_run is None and ping(port, expected_root=rec_root):
        url = panel_url(port, run_id)
        if open_mode == "window":
            open_window(url, profile)
        else:
            webbrowser.open(url)
        _say(f"optiscout 面板已在运行：{url}")
        return 0
    bind_port = 0 if extra_run is not None else port
    try:
        srv = PanelServer(("127.0.0.1", bind_port), cfg, extra_run=extra_run)
    except OSError:
        srv = PanelServer(("127.0.0.1", 0), cfg, extra_run=extra_run)
    port = srv.server_address[1]
    url = panel_url(port, run_id)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    _say(f"optiscout 面板：{url}（只读；Ctrl+C 结束）")
    try:
        if open_mode == "window":
            proc = open_window(url, profile)
            if proc is not None:
                proc.wait()
                if not _after_window(srv, time.monotonic()):
                    return 0
            _idle_exit(srv, IDLE_EXIT)
        else:
            if open_mode == "browser":
                webbrowser.open(url)
            while True:
                time.sleep(3600)
    except KeyboardInterrupt:
        pass
    finally:
        srv.shutdown()
        srv.server_close()
    return 0
