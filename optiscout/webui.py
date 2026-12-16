"""优化侦察本地只读网页面板：纯标准库 http.server + Edge/Chrome 应用模式窗口。

严格只绑 127.0.0.1、只读（仅 GET/HEAD，其余所有方法返回 405 + Allow: GET, HEAD）、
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

from .common import ROOT, check_path
from .privacy import redact, safe_data, valid_url
from .records import build_resume_cmd, load_run_state, optional, report_is_ready
from .report import build_report_data
from .winutil import expand

APP_ID = "optiscout-panel"
DEFAULT_PORT = 8772
STATIC = Path(__file__).resolve().parent / "static"
STATIC_FILES = {
    "index.html": "text/html",
    "app.js": "text/javascript",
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


def _record_root(cfg: dict) -> Path:
    return check_path(Path(expand(cfg["record_root"])).resolve())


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
    if isinstance(raw, str) and raw in ("running", "done", "partial", "failed"):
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


def _normalize_report_links(report: dict, state: dict) -> dict:
    report = dict(report)
    report["simulated"] = bool(report.get("simulated") or state.get("simulated"))
    for list_key in ("items", "top3"):
        rows = []
        for item in _arr(report.get(list_key)):
            if not isinstance(item, dict):
                continue
            row = dict(item)
            row["refs"] = [_normalize_ref(r) for r in _arr(item.get("refs")) if isinstance(r, dict)]
            rows.append(row)
        report[list_key] = rows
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
        return _normalize_report_links(report, state)
    # 仅兼容历史已完成 report 的旧版 report.json（只含 markdown/count），并核验批次一致性且保留 simulated 标记。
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
        return _normalize_report_links(built, state)
    except Exception:
        return None


def _load_patrol(root: Path, folder: Path, project_key: str | None) -> dict:
    patrol_doc = _safe_json(folder / "patrol.json")
    proj_state = None
    if isinstance(project_key, str) and SAFE_KEY_RE.fullmatch(project_key):
        try:
            proj_dir = check_path((root / "_projects" / project_key).resolve())
            proj_dir.relative_to(root.resolve())
            proj_state = _safe_json(proj_dir / "patrol_state.json")
        except ValueError:
            proj_state = None
    changes = []
    if patrol_doc:
        for row in _arr(patrol_doc.get("changes")):
            if not isinstance(row, dict):
                continue
            ref = _normalize_ref(_obj(row.get("ref"))) if isinstance(row.get("ref"), dict) else None
            cid = str(row.get("id") or "")
            changes.append({
                "id": cid,
                "decision": str(row.get("decision") or "watch"),
                "change_type": str(row.get("change_type") or ""),
                "candidate_id": str(row.get("candidate_id") or ""),
                "title": str(row.get("title") or "未命名变化"),
                "summary": str(row.get("summary") or ""),
                "problem": str(row.get("problem") or ""),
                "expected_gain": str(row.get("expected_gain") or ""),
                "cost": str(row.get("cost") or ""),
                "ref": ref,
                "dismissed": bool(row.get("dismissed")),
                "next_cmd": str(row.get("next_cmd") or (f"optiscout plan --from-patrol {cid}" if cid else "")),
                "dismiss_cmd": str(row.get("dismiss_cmd") or (f'optiscout dismiss {cid} "暂不需要"' if cid else "")),
            })
    return {
        "available": bool(patrol_doc or proj_state),
        "is_patrol_run": bool(patrol_doc),
        "baseline_run": (patrol_doc or proj_state or {}).get("baseline_run"),
        "is_initial_baseline": bool((patrol_doc or {}).get("is_initial_baseline")),
        "incomplete": bool((patrol_doc or {}).get("incomplete")),
        "last_tracked": (proj_state or {}).get("last_tracked"),
        "last_wide_search": (proj_state or {}).get("last_wide_search"),
        "changes": changes,
        "summary": str((patrol_doc or {}).get("summary") or ""),
        "patrol_md": _exists_rel(folder, "patrol.md"),
    }


def _load_plans(folder: Path) -> list[dict]:
    plans_dir = folder / "plans"
    if not plans_dir.is_dir() or plans_dir.is_symlink() or plans_dir.is_junction():
        return []
    out = []
    for path in sorted(plans_dir.glob("*.json")):
        doc = _safe_json(path)
        if not doc:
            continue
        pid = str(doc.get("id") or path.stem)
        md_rel = _exists_rel(folder, str(doc.get("md_file") or f"plans/{path.stem}.md"))
        refs = [_normalize_ref(ref) for ref in _arr(doc.get("refs")) if isinstance(ref, dict)]
        out.append({
            "id": pid,
            "title": str(doc.get("title") or pid),
            "status": str(doc.get("status") or "draft"),
            "candidate_id": str(doc.get("candidate_id") or ""),
            "goal": str(doc.get("goal") or ""),
            "files": [str(x) for x in _arr(doc.get("files"))],
            "refs": refs,
            "license_conclusion": str(doc.get("license_conclusion") or ""),
            "problem": str(doc.get("problem") or ""),
            "expected_gain": str(doc.get("expected_gain") or ""),
            "cost": str(doc.get("cost") or ""),
            "verify_commands": [str(x) for x in _arr(doc.get("verify_commands"))],
            "stop_conditions": [str(x) for x in _arr(doc.get("stop_conditions"))],
            "baseline_head": doc.get("baseline_head"),
            "content_digest": str(doc.get("content_digest") or ""),
            "stale_reason": str(doc.get("stale_reason") or ""),
            "md_file": md_rel,
            "approve_cmd": f'optiscout approve {pid} --run-dir "{folder}"',
            "reject_cmd": f'optiscout reject {pid} --run-dir "{folder}" "需要调整"',
        })
    return out


def run_stamp(folder: Path) -> str:
    parts = []
    for name in STAMP_FILES:
        try:
            st = (folder / name).stat()
            parts.append(f"{st.st_mtime_ns}:{st.st_size}")
        except OSError:
            parts.append("-")
    plans_dir = folder / "plans"
    if plans_dir.is_dir() and not plans_dir.is_symlink():
        try:
            items = sorted((p.name, p.stat().st_mtime_ns, p.stat().st_size) for p in plans_dir.iterdir() if p.is_file())
            parts.append(str(hash(tuple(items))))
        except OSError:
            parts.append("-")
    return "|".join(parts)


def run_summary(folder: Path, state: dict, report: dict | None, *, run_id: str | None = None, plans_count: int = 0) -> dict:
    target = str(state.get("target") or "")
    proj_name = str(state.get("project_name") or (Path(target).name if target else folder.name))
    counts = _obj((report or {}).get("counts"))
    top3 = _arr((report or {}).get("top3"))
    adopt = _arr((report or {}).get("adopt_libraries"))
    adopt_ids = {r.get("id") for r in adopt if isinstance(r, dict) and isinstance(r.get("id"), str) and r.get("id")}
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
        "replace_count": len(adopt_ids) or _int(counts.get("replace_with_library")),
        "total_count": _int(counts.get("total")),
        "verified_count": _int(counts.get("verified")),
        "plans_count": _int(plans_count),
    }


def run_view(cfg: dict, folder: Path, *, run_id: str | None = None) -> dict:
    stamp = run_stamp(folder)
    bundle = load_run_state(folder)
    state = bundle.get("state")
    if not isinstance(state, dict):
        raise ValueError("state.json 缺失或格式无效")
    report = _resolve_report(folder, bundle)
    root = _record_root(cfg)
    project_key = state.get("project_key") or _obj(bundle.get("profile")).get("project_key")
    patrol = _load_patrol(root, folder, project_key)
    plans = _load_plans(folder)
    summary = run_summary(folder, state, report, run_id=run_id, plans_count=len(plans))
    target = summary["target"]
    resume_cmd = build_resume_cmd(
        state,
        command="patrol" if summary["kind"] == "patrol" else "run",
        target=target or None,
        run_dir=folder,
    ) or f'optiscout run "{folder}"'
    files = {
        "report_md": _exists_rel(folder, "report.md") if report is not None else None,
        "patrol_md": _exists_rel(folder, "patrol.md"),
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
        "patrol_cmd": f'optiscout patrol "{target}"' if target else "optiscout patrol <项目目录>",
        "batch2_ready": {"plan": False, "patrol": False, "approve": False},
        "state": state,
        "stages": _obj(state.get("stages")),
        "tamper_detail": state.get("tamper_warning"),
        "error": state.get("error"),
        "events": bundle.get("events") or [],
        "profile": bundle.get("profile") or _obj((report or {}).get("profile")),
        "report": report,
        "patrol": patrol,
        "plans": plans,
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

    def __init__(self, addr, cfg: dict, *, extra_run: Path | None = None):
        super().__init__(addr, Handler)
        self.cfg = cfg
        self.extra_run = check_path(extra_run.resolve()) if extra_run is not None else None
        self.extra_run_id = _external_run_id(self.extra_run) if self.extra_run is not None else None
        self.last_hit = time.monotonic()
        self._cache: dict[str, tuple] = {}
        self._lock = threading.Lock()

    def run_map(self) -> tuple[dict[str, Path], str | None]:
        out: dict[str, Path] = {}
        warning: str | None = None
        try:
            root = _record_root(self.cfg)
            root_ok = root.is_dir()
        except (OSError, ValueError):
            root = None
            root_ok = False
            warning = "无法读取运行记录目录，请检查目录权限或配置"
        if root is not None and root_ok:
            try:
                for folder in root.iterdir():
                    try:
                        if folder.name == "_projects" or folder.is_symlink() or folder.is_junction() or not folder.is_dir():
                            continue
                        if (folder / "state.json").is_file():
                            out[folder.name] = folder
                    except OSError:
                        continue
            except OSError:
                warning = "无法读取运行记录目录，请检查目录权限"
        if self.extra_run is not None and self.extra_run_id:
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
        for name, folder in sorted(mapping.items(), reverse=True):
            try:
                key = run_stamp(folder)
            except OSError:
                skipped += 1
                continue
            with self._lock:
                hit = self._cache.get(name)
            if not hit or hit[0] != key:
                try:
                    state = optional(folder / "state.json")
                    if not state or state.get("kind") == "probe":
                        with self._lock:
                            self._cache.pop(name, None)
                        continue
                    report = optional(folder / "report.json") if report_is_ready(state) else None
                    plans_dir = folder / "plans"
                    plans_n = (
                        len(list(plans_dir.glob("*.json")))
                        if plans_dir.is_dir() and not plans_dir.is_symlink()
                        else 0
                    )
                    summary = run_summary(folder, state, report, run_id=name, plans_count=plans_n)
                except Exception:  # noqa: BLE001 - 单条损坏记录不能拖垮列表
                    with self._lock:
                        self._cache.pop(name, None)
                    skipped += 1
                    continue
                hit = (key, summary)
                with self._lock:
                    self._cache[name] = hit
            runs.append(hit[1])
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
            "record_root": str(_record_root(self.cfg)),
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
        try:
            if path in ("/", "/index.html"):
                return self._static("index.html")
            if path.startswith("/static/"):
                return self._static(path[len("/static/"):])
            if path == "/favicon.ico":
                return self._static("icon.svg")
            if path == "/api/ping":
                return self._json({"app": APP_ID, "version": 1, "record_root": str(_record_root(self.server.cfg))})
            if path == "/api/runs":
                return self._json(self.server.runs_payload())
            mapping, _ = self.server.run_map()
            run_id = q.get("id", "")
            folder = mapping.get(run_id)
            if folder is None:
                return self._json({"error": "找不到这条运行记录"}, 404)
            if path == "/api/run":
                if q.get("stamp") and q["stamp"] == run_stamp(folder):
                    return self._json({"unchanged": True})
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

    do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _refuse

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


def _looks_like_path(value: str) -> bool:
    return any(sep in value for sep in ("\\", "/", ":")) or value.startswith(".")


def _resolve_initial_run(cfg: dict, initial_run: str | None) -> tuple[str, Path | None]:
    if not initial_run:
        return "", None
    root = _record_root(cfg)
    p = Path(initial_run)
    is_path = _looks_like_path(initial_run)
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
    rec_root = _record_root(cfg)
    run_id, extra_run = _resolve_initial_run(cfg, initial_run)
    if open_mode != "none" and extra_run is None and ping(port, expected_root=rec_root):
        url = panel_url(port, run_id)
        if open_mode == "window":
            open_window(url, profile)
        else:
            webbrowser.open(url)
        _say(f"优化侦察面板已在运行：{url}")
        return 0
    bind_port = 0 if extra_run is not None else port
    try:
        srv = PanelServer(("127.0.0.1", bind_port), cfg, extra_run=extra_run)
    except OSError:
        srv = PanelServer(("127.0.0.1", 0), cfg, extra_run=extra_run)
    port = srv.server_address[1]
    url = panel_url(port, run_id)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    _say(f"优化侦察面板：{url}（只读；Ctrl+C 结束）")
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
