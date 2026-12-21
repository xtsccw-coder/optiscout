"""按白名单计划在单独的 Git 工作树中执行、验证和交叉审查。"""
import json
import math
import os
import re
import stat
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from . import benchmark, differential, edits
from .providers import ADAPTERS
from .backends import Backend, repair_prompt
from .budget import BudgetController, BudgetExceeded
from .common import (check_path, config, digest, number, prompt, read, resolve_role,
                     save, validate_improve_roles, write_lock)
from .evidence import directory, plain, publish, result
from .plan import _digest, _folder, _id, _ledger, _load, _state, measurement_issues, verify_plan_approval
from .privacy import redact, safe_data
from .records import extract_resume_options
from .snapshot import Tamper, diff_snapshots, reparse, safe_tree, strict_snapshot, tree_entries
from .winutil import fs_path, run_process
from .worktree import (OID, PROTECTED, RoundLimit, Violation, check_location, commit, final_diff, git,
                       dirty_files, head, local_env, remove_worktree, repository, scope, status, validate_path)


class ReviewInterrupted(RuntimeError):
    """只读调用未获得可用结论，允许从审查阶段重试。"""


def archive_calls(source, destination, sequence):
    """临时调用目录不可信。只归档本次普通文件，脚本日志保留层级并脱敏。"""
    safe_tree(source)
    plain(destination).mkdir(exist_ok=True)
    script = fs_path(source) / "codex"
    for path, _ in tree_entries(source):
        if not path.is_file():
            continue
        if path.is_relative_to(script):
            target = fs_path(destination) / f"codex-{sequence:03}"
            for part in path.relative_to(script).parts[:-1]:
                plain(target).mkdir(exist_ok=True)
                target /= part
            plain(target).mkdir(exist_ok=True)
            with (target / path.name).open("x", encoding="utf8") as stream:
                stream.write(redact(path.read_text(encoding="utf-8-sig", errors="replace")))
        elif path.parent == fs_path(source) and path.name.endswith((".prompt.md", ".raw.json")):
            path.replace(plain(destination / path.name))


def approved(folder, pid, root):
    ok, reason = verify_plan_approval(folder, pid)
    if not ok:
        if "重新侦察" in reason or "基线不一致" in reason or "重新定方案" in reason:
            raise ValueError(reason)
        next_cmd = f'optiscout approve "{folder}" {pid}'
        if "漂移" in reason or "修改" in reason:
            next_cmd = f'optiscout plan "{folder}"，再运行 optiscout approve "{folder}" 新编号'
        raise ValueError(f"{reason}，请核对后运行 {next_cmd}")
    doc, _, md = _load(folder, pid)
    approval = _ledger(folder).get(pid)
    if (not approval or approval != doc["approval"] or approval.get("decision") != "approved"
            or _digest(doc, md) != approval.get("content_digest")
            or Path(_state(folder)["target"]).resolve() != root):
        raise ValueError("检查期间批准记录或目标发生变化，请重新核对计划并 approve")
    if not doc["baseline_head"]:
        raise ValueError("仓库没有基线提交，请先运行 git status 并完成首次提交，再重新 plan 和 approve")
    if head(root) != doc["baseline_head"]:
        raise ValueError(f'HEAD 已漂移，请重新运行 optiscout plan "{folder}" 并 approve 新编号')
    return doc, md.read_text("utf8")


def settings(cfg):
    opts = cfg["improve"]
    if "pivot_after" in opts:
        pivot_after = number(opts["pivot_after"], "pivot_after", integer=True)
    elif "fork_after" in opts:
        pivot_after = number(opts["fork_after"], "fork_after", integer=True)
    else:
        raise ValueError("缺少 improve.pivot_after 配置")
    for key in ("max_files", "max_lines", "max_rounds", "stop_after", "max_rework"):
        number(opts[key], key, integer=True, zero=key == "max_rework")
    for key in ("command_timeout", "max_seconds"):
        number(opts[key], key)
    if (type(opts["allow_binary"]) is not bool or not isinstance(opts["protected_paths"], list)
            or not all(isinstance(p, str) and p for p in opts["protected_paths"])):
        raise ValueError("请检查 improve.allow_binary 和 protected_paths 类型")
    return dict(opts, pivot_after=pivot_after)


ATTEMPT_MAX_CHARS = 200
HISTORY_MAX_ITEMS = 12
HISTORY_MAX_CHARS = 4000
TRIED_MAX_ITEMS = 12
TRIED_MAX_CHARS = 3000

_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_CTRL_NON_NL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
_CTRL_ALL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_SCRIPT_HEADER_RE = re.compile(
    r"^(?:会话\s*ID|线路|沙箱|记录|session[_\s-]*id|route|sandbox|log)\s*[:：]", re.I
)
_ATTEMPT_LINE_RE = re.compile(
    r"^(?:(?:[-*+]|\d+[.)])\s+)?(\*{1,2})?本轮尝试(\*{1,2})?\s*[:：]\s*(.*)$"
)
_LIST_ITEM_RE = re.compile(r"^(?:[-*+]|\d+[.)])\s+")
_SECTION_PREFIX_RE = re.compile(
    r"^(\*{1,2})?(?:做了什么|改动说明|修改说明|本轮改动|摘要|总结|summary)(\*{1,2})?\s*[:：]\s*(.*)$",
    re.I,
)
_BARE_LABEL_RE = re.compile(
    r"^(?:做了什么|改动说明|修改说明|本轮改动|摘要|总结|summary)\s*[:：]?$", re.I
)


def _clean_single_line(value, limit=ATTEMPT_MAX_CHARS):
    s = "" if value is None else str(value)
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    s = _ANSI_RE.sub("", s)
    s = _CTRL_NON_NL_RE.sub("", s)
    s = redact(s)
    s = " ".join(s.replace("\t", " ").split())
    s = _CTRL_ALL_RE.sub("", s)
    s = redact(s)
    if limit and len(s) > limit:
        s = s[: limit - 1].rstrip() + "…"
    return s


def _unwrap_reply_body(raw):
    s = "" if raw is None else str(raw)
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    s = _ANSI_RE.sub("", s)
    s = _CTRL_NON_NL_RE.sub("", s)
    stripped = s.strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        try:
            obj = json.loads(stripped)
        except ValueError:
            obj = None
        if isinstance(obj, dict):
            picked = ""
            for key in ("attempt", "summary", "text", "message", "response", "result"):
                val = obj.get(key)
                if isinstance(val, str) and val.strip():
                    picked = val
                    break
            if picked:
                s = picked
            elif not obj or all(v in (None, "", [], {}) for v in obj.values()):
                s = ""
    if "----- Codex 汇报 -----" in s:
        s = s.partition("----- Codex 汇报 -----")[2]
    if s.strip().startswith("(没有拿到最终消息"):
        return ""
    lines = s.splitlines()
    start = 0
    while start < len(lines):
        line = lines[start].strip()
        if not line or _SCRIPT_HEADER_RE.match(line):
            start += 1
            continue
        break
    return "\n".join(lines[start:])


def _first_point(lines):
    idx = 0
    while idx < len(lines) and not lines[idx].strip():
        idx += 1
    if idx >= len(lines):
        return ""
    first = lines[idx].strip()
    if re.match(r"^#{1,6}\s+\S", first):
        nxt = idx + 1
        while nxt < len(lines) and not lines[nxt].strip():
            nxt += 1
        if nxt < len(lines):
            idx = nxt
            first = lines[idx].strip()
        else:
            return re.sub(r"^#{1,6}\s+", "", first).strip()
    is_list = bool(_LIST_ITEM_RE.match(first))
    content = _LIST_ITEM_RE.sub("", first, count=1).strip() if is_list else first
    sec = _SECTION_PREFIX_RE.match(content)
    if sec:
        lead_star, mid_star, rest = sec.group(1), sec.group(2), sec.group(3).strip()
        if lead_star and not mid_star and rest.startswith(lead_star):
            rest = rest[len(lead_star):].strip()
        content = rest
    elif _BARE_LABEL_RE.match(content.strip("*`_ ")):
        content = ""
    parts = [content] if content else []
    j = idx + 1
    if not parts:
        while j < len(lines) and not lines[j].strip():
            j += 1
    while j < len(lines):
        cur = lines[j].strip()
        if not cur:
            if parts:
                break
            j += 1
            continue
        if parts and (_LIST_ITEM_RE.match(cur) or re.match(r"^#{1,6}\s+", cur)):
            break
        if not parts and _LIST_ITEM_RE.match(cur):
            cur = _LIST_ITEM_RE.sub("", cur, count=1).strip()
        if parts and cur == parts[-1] and cur.startswith("[疑似密钥:"):
            j += 1
            continue
        parts.append(cur)
        j += 1
    if parts:
        return " ".join(parts)
    return first.strip("* ")


def _diff_attempt_fallback(scope_info=None, changed=None):
    files = []
    lines = None
    if isinstance(scope_info, dict):
        raw_files = scope_info.get("files")
        if isinstance(raw_files, dict):
            files = sorted(str(k) for k in raw_files)
        elif isinstance(raw_files, list):
            files = sorted(str(k) for k in raw_files)
        if type(scope_info.get("lines")) is int:
            lines = scope_info["lines"]
    if not files and changed:
        cleaned = [str(p).rstrip("/") for p in changed if str(p).strip()]
        non_dir = [str(p) for p in changed if str(p).strip() and not str(p).endswith("/")]
        files = sorted(dict.fromkeys(non_dir or cleaned))
    if not files:
        return "未产生可验证的文件改动"
    shown = "、".join(files[:3])
    if len(files) > 3:
        shown += f" 等 {len(files)} 个文件"
    if lines is not None:
        return f"改了 {shown}，共 {lines} 行"
    return f"改了 {shown}"


def extract_attempt(reply_text, *, scope_info=None, changed=None):
    body = _unwrap_reply_body(reply_text)
    if body.strip():
        raw_lines = body.splitlines()
        for idx, line in enumerate(raw_lines):
            m = _ATTEMPT_LINE_RE.match(line.strip())
            if not m:
                continue
            lead_star, mid_star, cand = m.group(1), m.group(2), m.group(3).strip()
            if lead_star and not mid_star and cand.startswith(lead_star):
                cand = cand[len(lead_star):].strip()
            if not cand:
                for nxt in raw_lines[idx + 1:]:
                    if nxt.strip():
                        cand = nxt.strip()
                        break
            cleaned = _clean_single_line(cand, limit=ATTEMPT_MAX_CHARS)
            if cleaned:
                return cleaned
        safe_lines = redact(body).splitlines()
        picked = _first_point(safe_lines)
        cleaned = _clean_single_line(picked, limit=ATTEMPT_MAX_CHARS)
        if cleaned:
            return cleaned
    return _clean_single_line(_diff_attempt_fallback(scope_info, changed), limit=ATTEMPT_MAX_CHARS)


def slim_history(rounds):
    if not isinstance(rounds, list) or not rounds:
        return []
    projected = []
    for r in rounds:
        if not isinstance(r, dict):
            continue
        projected.append({
            "round": r.get("round"),
            "attempt": _clean_single_line(r.get("attempt", ""), limit=ATTEMPT_MAX_CHARS),
            "metric": r.get("metric"),
            "kept": bool(r.get("kept")),
            "reason": _clean_single_line(r.get("reason", ""), limit=200),
        })
    if not projected:
        return []
    base = [projected[0]] if projected[0].get("round") == 0 else []
    tail_src = projected[1:] if base else projected
    selected = []
    used = len(json.dumps(base, ensure_ascii=False)) if base else 2
    for item in reversed(tail_src):
        if len(base) + len(selected) >= HISTORY_MAX_ITEMS:
            break
        cost = len(json.dumps(item, ensure_ascii=False)) + 2
        if selected and used + cost > HISTORY_MAX_CHARS:
            break
        selected.append(item)
        used += cost
    selected.reverse()
    return base + selected


def failed_attempts(rounds):
    if not isinstance(rounds, list):
        return []
    items = []
    for r in rounds:
        if isinstance(r, dict) and not r.get("kept") and r.get("attempt"):
            cleaned = _clean_single_line(r.get("attempt", ""), limit=ATTEMPT_MAX_CHARS)
            if cleaned:
                items.append(cleaned)
    selected = []
    used = 2
    for item in reversed(items):
        if len(selected) >= TRIED_MAX_ITEMS:
            break
        cost = len(json.dumps(item, ensure_ascii=False)) + 2
        if selected and used + cost > TRIED_MAX_CHARS:
            break
        selected.append(item)
        used += cost
    selected.reverse()
    return selected


def review_data(data):
    if (not isinstance(data, dict) or data.get("verdict") not in ("pass", "rework", "reject")
            or not isinstance(data.get("issues"), list)):
        raise ValueError("审查结论格式无效，不能采纳")
    issues = []
    for issue in data["issues"]:
        if (not isinstance(issue, dict) or issue.get("severity") not in
                ("critical", "high", "major", "blocker", "medium", "low", "info", "严重")
                or not isinstance(issue.get("message"), str) or not issue["message"].strip()):
            raise ValueError("审查意见缺少有效的严重级别或说明")
        issues.append(dict(severity=issue["severity"], message=redact(issue["message"])))
    conflict = data["verdict"] == "pass" and any(
        i["severity"] in ("critical", "high", "major", "blocker", "严重") for i in issues)
    return dict(verdict="rework" if conflict else data["verdict"], issues=issues, conflict=conflict)


def measure(metric, output, wt, timeout):
    if "regex" in metric:
        # 正则由模型提出，单独限时，避免灾难性回溯堵住主进程。
        script = ("import sys,re,json\n"
                  "p,s=json.loads(sys.stdin.buffer.read())\n"
                  "m=re.search(p,s,re.M)\nprint(float(m[1] if m.groups() else m[0]))")
        proc = run_process([sys.executable, "-I", "-B", "-c", script], cwd=wt,
                           input_text=json.dumps([metric["regex"], output]), timeout=timeout, env=local_env())
        if proc.timed_out or proc.returncode:
            raise ValueError("正则未能及时提取指标")
        value = proc.stdout
    else:
        value = json.loads(output)
        for key in metric["json_path"].removeprefix("$.").split("."):
            value = value[int(key)] if isinstance(value, list) else value[key]
    if isinstance(value, bool) or not math.isfinite(float(value)):
        raise ValueError("指标必须为有限数")
    return float(value)


def _meets_threshold(delta, threshold):
    return delta > 0 and (delta >= threshold or math.isclose(delta, threshold, rel_tol=1e-12))


def _original_results(path, state, spec):
    """断点不向模型提供原版答卷。核对本地文件、原提交、计划及第 0 轮指纹。"""
    try:
        data = read(plain(path / "comparison-baseline.json"))
        original = next(c for c in state["checks"] if c["kind"] in ("metric", "comparison") and c["ok"]
                        and c["commit"] == state["baseline_head"])
        info = original["comparison"]
        if (data["baseline_head"] == state["baseline_head"] and data["content_digest"] == state["content_digest"]
                and info["status"] == "baseline" and info["count"] == len(data["rows"]) == spec["count"]
                and data["inputs_sha256"] == info["inputs_sha256"] == spec["inputs_sha256"]
                and digest(data["rows"]) == info["results_sha256"]):
            return data["rows"]
    except (StopIteration, OSError, KeyError, TypeError, ValueError):
        pass
    raise ValueError("原版对照记录缺失或与获批基线不符，已停止。请核对现场并重新定方案")


def _require_comparison(path, wt, state, doc):
    """只接受最终改动对应的对照证据，允许整理提交时提交号变化、树对象不变。"""
    if not (spec := doc.get("comparison")):
        return
    metric = doc.get("metric")
    kind = "metric" if metric else "comparison"
    original = _original_results(path, state, spec)
    tip = state["final_commit"]
    tree = git(wt, "rev-parse", tip + "^{tree}")
    keep = next((r for r in reversed(state["rounds"]) if r["kept"] and r["round"] > 0), None)
    squashed = state.get("squashed") or {}
    if keep and (keep["commit"] == tip or (keep["commit"] == squashed.get("source") and tree == squashed.get("tree"))):
        for check in state["checks"]:
            info = check.get("comparison") or {}
            if (check["kind"] == kind and check["ok"] and check["commit"] == keep["commit"]
                    and (not metric or check["command"] == metric["command"]) and info.get("status") == "matched"
                    and info.get("tree") == tree and info.get("count") == spec["count"]
                    and info.get("inputs_sha256") == spec["inputs_sha256"]
                    and info.get("results_sha256") == digest(original) and info.get("differences") == 0):
                return
    raise ValueError("最终改动缺少匹配的原版对照证据，不能采纳")


class Improvement:
    def __init__(self, folder, root, doc, md, cfg, budget, on_event):
        self.folder, self.root, self.doc, self.md = folder, root, doc, md
        self.path = directory(folder, doc["id"])
        self.wt = plain(self.path / "worktree")
        self.cfg, self.opts, self.budget = cfg, settings(cfg), budget
        self.metric, self.on_event = doc.get("metric"), on_event
        self.comparison = doc.get("comparison")
        self.has_baseline = bool(self.metric or self.comparison)
        self.start = time.monotonic()
        self.roles = {role: resolve_role(cfg, role) for role in ("executor", "reviewer")}
        self.identity = {role: [name, opts.get("model")] for role, (name, opts) in self.roles.items()}
        self.s = {}

    def prepare(self):
        file = plain(self.path / "evidence.json")
        warnings = [message for _, message in measurement_issues(self.doc)]
        if file.exists():
            s = self.s = read(file)
            s.setdefault("review_mode", validate_improve_roles(self.cfg, allow_fake=True))
            if (s["plan_id"] != self.doc["id"] or s["content_digest"] != self.doc["content_digest"]
                    or s["baseline_head"] != self.doc["baseline_head"] or s["roles"] != self.identity):
                raise ValueError("断点与计划或模型分工不一致，请检查旧现场后 discard")
            if s["status"] in ("failed", "discarded", "adopted") or s.get("tamper_warning"):
                raise ValueError(s["summary"] + "，该计划已停止，请核对现场并重新定方案")
            check_location(self.root, self.wt, s)
            dirty = status(self.wt)
            if s["phase"] == "writing" or dirty or s.get("tree_digest") != digest(strict_snapshot(self.wt)):
                raise ValueError("上次写入中断或工作树有变化，已检查 HEAD 和工作区，请人工核对现场，未重派执行者")
            if s["phase"] in ("verify", "review", "done"):
                checked, sha, _ = final_diff(self.wt, self.doc, self.opts, s["final_commit"])
                if sha != s.get("diff_sha256") or checked != s.get("scope"):
                    raise ValueError("断点与实际差异不一致，请人工核对工作树")
            if self.comparison:
                if s["phase"] in ("review", "done"):
                    _require_comparison(self.path, self.wt, s, self.doc)
                elif s["phase"] != "baseline" or s["checks"]:
                    _original_results(self.path, s, self.comparison)
            self.budget.calls_used = s["budget"]["calls_used"]
            self.budget.input_chars_used = s["budget"]["input_chars_used"]
            self.start -= s["elapsed_seconds"]
            missing = [message for message in warnings if message not in s["warnings"]]
            if missing:
                s["warnings"].extend(missing)
                self.checkpoint(s["summary"])
            return
        if self.wt.exists():
            raise ValueError("工作树已存在且无有效断点，请先人工检查")
        branch = f"optiscout/{self.doc['id']}-{datetime.now():%Y%m%d-%H%M%S}"
        base = self.doc["baseline_head"]
        self.path.mkdir(parents=True, exist_ok=True)
        if status(self.root):
            warnings.append("主工作区有未提交改动，本次仅从获批提交创建独立工作树。")
        git(self.root, "worktree", "add", "-b", branch, self.wt, base)
        self.s = dict(review_mode=validate_improve_roles(self.cfg, allow_fake=True), plan_id=self.doc["id"], content_digest=self.doc["content_digest"], roles=self.identity,
                      baseline_head=base, branch=branch, worktree=str(self.wt), final_commit=base,
                      git_dir=str(Path(git(self.wt, "rev-parse", "--absolute-git-dir")).resolve()), best_commit=base,
                      phase="baseline" if self.has_baseline else "execute", status="running",
                      max_rounds=self.opts["max_rounds"] if self.metric else 1, reworks=0, stalled=0,
                      pivoted=False, pivot_pending=False,
                      rounds=[], checks=[], reviews=[], calls=[], warnings=warnings, verification="待验证",
                      review=None, feedback=[], manual_acceptance=self.doc["manual_acceptance"])
        try:
            check_location(self.root, self.wt, self.s)
            if status(self.wt):
                raise ValueError("新建工作树不干净，请检查 Git 过滤器和换行设置")
            self.s["tree_digest"] = digest(strict_snapshot(self.wt))
            self.checkpoint("已从获批基线创建独立工作树", "improve_start")
        except (Exception, KeyboardInterrupt) as exc:
            self.s.update(status="failed", error_type=type(exc).__name__)
            if isinstance(exc, Tamper):
                self.s["tamper_warning"] = {"message": redact(exc)}
            self.checkpoint(redact(exc) or "建树中断，请检查现场", "improve_stopped")
            raise

    def checkpoint(self, message, event="improve_progress"):
        self.s.update(summary=redact(message), elapsed_seconds=round(time.monotonic() - self.start, 3),
                      budget=self.budget.snapshot())
        publish(self.folder, self.s, event, self.on_event)

    def remaining(self, limit):
        left = self.opts["max_seconds"] - (time.monotonic() - self.start)
        if left <= 0:
            self.s["budget_reason"] = "seconds"
            raise BudgetExceeded("已达到改进总时限，请提高 improve.max_seconds 后续跑")
        return min(limit, left)

    def snapshots(self):
        safe_tree(self.wt)
        protected = {name.replace("\\", "/") for name in self.doc["files"]}
        root_snapshot = strict_snapshot(self.root, metadata_only=True, protected=protected)
        root_snapshot["git_status"] = status(self.root)
        outside = {"主工作区": root_snapshot, "运行目录": strict_snapshot(self.folder, self.wt)}
        common = Path(self.s["git_dir"]).parent.parent
        if not common.is_relative_to(self.root):
            outside["Git 元数据"] = strict_snapshot(common, metadata_only=True)
        return outside, strict_snapshot(self.wt)

    @contextmanager
    def guard(self, role):
        outside, before = self.snapshots()
        if digest(before) != self.s["tree_digest"]:
            raise Tamper("工作树在两次操作之间被修改，已停止并保留现场")
        changed = []
        try:
            yield changed
        finally:
            try:
                current, after = self.snapshots()
                changes = {k: d for k in outside if (d := diff_snapshots(outside[k], current[k]))["changed"]}
                files, new = before["files"], after["files"]
                changed.extend(n for n in files.keys() | new.keys() if files.get(n) != new.get(n))
                if role == "executor":
                    self.created = new.keys() - files.keys()
                elif role == "command" and changed:
                    candidates = [n for n in changed if n in new and
                                  (set(n.casefold().split("/")) & {"target", "coverage", ".pytest_cache", ".hypothesis",
                                   "dist", "obj", "bin", ".gradle", ".vite", "__pycache__"}
                                   or n.endswith(".tsbuildinfo"))]
                    if candidates:
                        proc = run_process(["git", "check-ignore", "--stdin", "-z"], cwd=self.wt,
                                           env=local_env(), input_text="\0".join(candidates) + "\0", timeout=15)
                        if not proc.returncode:
                            ignored = set(proc.stdout.split("\0"))
                            changed[:] = [n for n in changed if n not in ignored]
                if role in ("reviewer", "command") and changed or ".git" in changed:
                    changes["独立工作树"] = diff_snapshots(before, after)
            except (OSError, ValueError) as exc:
                changes = {"快照失败": redact(exc)}
            if changes:
                self.s["tamper_warning"] = changes
                owner = {"command": "检查命令", "executor": "执行者", "reviewer": "审查员"}[role]
                details = [f"{area} " + "、".join(n for k in ("added", "deleted", "modified") for n in d[k])
                           if isinstance(d, dict) else str(d) for area, d in changes.items()]
                raise Tamper(f"{owner}期间检测到异常改动，已作废结果并保留现场，涉及" + "、".join(details))

    def model(self, role, *, repair=None, **extra):
        s = self.s
        message = repair if repair is not None else prompt(role, safe_data(dict(plan=self.doc, brief=self.md, **extra)))
        name, cfg = self.roles[role]
        patch = role == "executor" and (name in ADAPTERS or name == "gemini" or
                (name == "fake" and self.cfg.get("desktop_edits")))
        if patch:
            sources = edits.editable(self.wt, self.doc, self.opts)
            message = edits.edit_request(message, sources)
        if self.remaining(self.cfg["timeout"]) < 1:
            s["budget_reason"] = "seconds"
            raise BudgetExceeded("剩余时间不足以调用模型")
        try:
            self.budget.reserve(message)
        except BudgetExceeded:
            s["required_input_chars"] = self.budget.input_chars_used + len(message)
            s["budget_reason"] = "calls" if self.budget.calls_used >= self.budget.max_calls else "input_chars"
            raise
        s.pop("required_input_chars", None)
        completed = s["rounds"][-1]["round"] if s["rounds"] else 0
        call = dict(role=role, backend=name, round=completed + int(role == "executor"))
        s["calls"].append(call)
        if role == "executor":
            s["phase"] = "writing"
        self.checkpoint("正在按计划修改" if role == "executor" else "正在独立审查", "model_start")
        start = time.monotonic()
        # 后端会自行写提示、答卷和脚本日志。放到运行目录旁，核对快照后才归档。
        try:
            with tempfile.TemporaryDirectory(dir=self.folder.parent, prefix=".optiscout-") as temp:
                backend = Backend(name, cfg, Path(temp))
                backend.index[role] = sum(c["role"] == role for c in s["calls"]) - 1
                backend.json_repair_retry = False
                with self.guard(role) as changed:
                    try:
                        timeout = int(self.remaining(self.cfg["timeout"]))
                        if timeout < 1:
                            s["budget_reason"] = "seconds"
                            raise BudgetExceeded("剩余时间不足以调用模型")
                    except BudgetExceeded:
                        s["phase"] = "execute" if role == "executor" else "review"
                        s["calls"].pop()
                        self.budget.calls_used -= 1
                        self.budget.input_chars_used -= len(message)
                        raise
                    reply = backend.call(message, cwd=self.wt, role=role,
                                         mode="write" if role == "executor" and not patch else "read",
                                         timeout=timeout, expect_json=role == "reviewer" or patch)
                    if patch and reply.ok:
                        import hashlib
                        from .plan import _path
                        for filename, content in edits.replacements(sources, reply.data, self.opts).items():
                            edits.replace_file(_path(self.wt, filename), content.encode(),
                                               hashlib.sha256(sources[filename].encode()).hexdigest())
                archive_calls(Path(temp), self.path / "calls", len(s["calls"]))
        finally:
            call["seconds"] = round(time.monotonic() - start, 3)
        call["ok"] = reply.ok
        if not reply.ok:
            if (role == "reviewer" and repair is None and self.cfg["json_repair_retry"] and
                    reply.error.startswith("响应 JSON 格式错误") and not changed and name != "fake"):
                return self.model(role, repair=repair_prompt(reply.text))
            if (reply.account_issue or "额度" in reply.error) and not changed:
                s["phase"] = "execute" if role == "executor" else "review"
                s["budget_reason"] = "backend"
                raise BudgetExceeded(reply.error)
            raise ValueError(reply.error or "模型调用失败，已保留现场")
        return reply, changed

    def check_candidate(self):
        """有性能指标时把对照结果记在同次测量里，单独换库时只比较行为。"""
        if self.metric:
            return self.command("metric", self.metric["command"])
        s = self.s
        for saved in s["checks"]:
            if saved["ok"] and not saved["timed_out"] and saved["kind"] == "comparison" and saved["commit"] == s["final_commit"]:
                return saved
        row = dict(kind="comparison", index=0, command=differential.note(self.comparison),
                   output=f"check-{len(s['checks']) + 1:03}.txt", summary="", seconds=0,
                   exit_code=None, timed_out=False, ok=True, commit=s["final_commit"])
        plain(self.path / row["output"]).write_text("", encoding="utf8")
        self.compare(row)
        s["checks"].append(row)
        self.checkpoint(row["summary"], "check_done")
        return row

    def compare(self, row):
        spec = self.comparison
        s = self.s
        first = s["phase"] == "baseline" and s["final_commit"] == s["baseline_head"]
        baseline = None if first else _original_results(self.path, s, spec)
        self.checkpoint(f"正在运行 {spec['count']} 组原版对照", "comparison_start")
        start = time.monotonic()
        with tempfile.TemporaryDirectory(dir=self.folder.parent, prefix=".compare-") as cache, self.guard("command"):
            info, rows = differential.compare(spec, self.wt, local_env(cache),
                                              self.remaining(self.opts["command_timeout"]), baseline)
        info["seconds"] = round(time.monotonic() - start, 3)
        info["tree"] = git(self.wt, "rev-parse", s["final_commit"] + "^{tree}")
        row["comparison"] = info
        row["seconds"] = round(row["seconds"] + info["seconds"], 3)
        if first and info["status"] == "baseline":
            save(plain(self.path / "comparison-baseline.json"), rows=rows, baseline_head=s["baseline_head"],
                 content_digest=s["content_digest"], inputs_sha256=spec["inputs_sha256"])
            note = f"原版对照已记录 {info['count']} 组稳定结果"
            if info["exceptions"]:
                note += f"，其中 {info['exceptions']} 组抛出异常，只比较异常类型"
            if coverage := differential.coverage_note(info):
                note += "。" + coverage
        elif not first and info["status"] == "matched":
            note = differential.matched_note(info)
        else:
            note = info["reason"]
            row["ok"] = False
            row.pop("value", None)
        row["summary"] = (row["summary"][-1200:] + "\n" + note).strip()
        with plain(self.path / row["output"]).open("a", encoding="utf8") as stream:
            stream.write("\n" + note + "\n")
            if not row["ok"] and (replay := differential.replay_input(spec, info)):
                stream.write(replay + "\n")

    def command(self, kind, cmd, index=0):
        # 同一提交上已经完成的检查可复用，避免多命令中途被打断时重跑前几条。
        for completed in self.s["checks"]:
            if (completed["ok"] and not completed["timed_out"] and completed["commit"] == self.s["final_commit"] and completed["kind"] == kind
                    and completed["command"] == cmd and completed["index"] == index):
                return completed
        shell = (f'cmd.exe /d /s /c "{cmd}"' if os.name == "nt" else ["/bin/sh", "-c", cmd])
        with tempfile.TemporaryDirectory(dir=self.folder.parent, prefix=".checks-") as cache, self.guard("command"):
            timeout = self.remaining(self.opts["command_timeout"])
            proc = run_process(shell, cwd=self.wt, timeout=timeout, env=local_env(cache))
        output = redact(proc.stdout + "\n" + proc.stderr)
        file = f"check-{len(self.s['checks']) + 1:03}.txt"
        plain(self.path / file).write_text(output, "utf8")
        row = dict(kind=kind, index=index, command=cmd, output=file, summary=output.strip()[-1600:],
                   seconds=round(proc.elapsed, 3), exit_code=proc.returncode, timed_out=proc.timed_out,
                   ok=not proc.returncode and not proc.timed_out, commit=self.s["final_commit"])
        if dirty := dirty_files(self.wt):
            self.s["tamper_warning"] = {"files": dirty}
            raise Tamper("检查命令改动了工作树，已停止并保留现场：" + "、".join(dirty))
        self.s["tree_digest"] = digest(strict_snapshot(self.wt))
        if kind == "metric" and row["ok"]:
            try:
                if self.metric.get("sampling") == benchmark.SAMPLING:
                    row.update(benchmark.timing_result(proc.stdout))
                else:
                    row["value"] = measure(self.metric, proc.stdout, self.wt, self.remaining(timeout))
            except (KeyError, IndexError, TypeError, ValueError, OverflowError):
                row.update(ok=False, summary="未能提取有效指标。" + row["summary"])
            if row["ok"] and self.comparison:
                self.compare(row)
        self.s["checks"].append(row)
        label = {"metric": "指标", "guard": "Guard", "verify": "验证"}[kind]
        outcome = "通过" if row["ok"] else "超时" if row["timed_out"] else "失败"
        if "value" in row:
            outcome = str(row["value"])
        self.checkpoint(f"{label} {outcome}　{cmd}", "check_done")
        return row

    def execute(self):
        s = self.s
        experiment = bool(self.metric and not s["reworks"])
        extra = dict(allowed_scope=self.doc["allowed_scope"],
                     prohibitions=self.doc["prohibitions"],
                     protected_paths=[*PROTECTED, *self.opts["protected_paths"]],
                     experiment=experiment, feedback=s["feedback"],
                     history=slim_history(s["rounds"]),
                     tried_and_failed=failed_attempts(s["rounds"]),
                     branch=s["branch"], best=s.get("best_value"))
        if experiment and s.get("pivot_pending"):
            stalled_n = s.get("pivot_stalled") or self.opts["pivot_after"]
            extra["pivot"] = True
            extra["pivot_instruction"] = (
                f"已经连续 {stalled_n} 轮没有突破，下面列出的思路都试过并失败了，请明确避开它们，换一种实现策略"
            )
        reply, changed = self.model("executor", **extra)
        pivot_applied = bool(extra.get("pivot"))
        s["pivot_pending"] = False
        s.pop("pivot_stalled", None)
        check_location(self.root, self.wt, s)
        base = s["final_commit"]
        row = dict(round=len(s["rounds"]) + (0 if self.has_baseline else 1), parent=base, branch=s["branch"], metric=None,
                   experiment=experiment, kept=False)
        if pivot_applied:
            # 换思路标在真正执行新策略的这一轮；触发轮另有 row["pivot"] 说明。
            row["pivot_applied"] = True
        staged = False
        no_change = False
        try:
            for name in sorted(changed):
                validate_path(self.wt, self.doc, self.opts, name.rstrip("/"), directory=name.endswith("/"))
            git(self.wt, "add", "-A", "--", ".")
            staged = True
            checked = scope(self.wt, self.doc, self.opts, base)
            if any(n not in checked["files"] for n in changed if not n.endswith("/")):
                raise Violation("存在未纳入 Git 差异的改动，请检查忽略规则或文件过滤器")
            if not checked["files"]:
                no_change = True
                raise Violation("执行者没有产生可验证的改动")
        except Violation as exc:
            row.update(attempt=extract_attempt(reply.text, scope_info=None, changed=changed),
                       reason=redact(exc), rejected_paths=sorted(map(redact, changed)))
            if staged:
                row["rejected_tree"] = git(self.wt, "write-tree")
            s["rounds"].append(row)
            s["scope"] = dict(ok=False, reason=row["reason"])
            check_location(self.root, self.wt, s)
            git(self.wt, "restore", "--source=HEAD", "--staged", "--worktree", "--", ".")
            safe_tree(self.wt)
            # 不加 --exclude-standard，保留忽略文件。由 Git 判断未跟踪，避免大小写别名误删。
            untracked = set(git(self.wt, "ls-files", "--others", "-z").split("\0"))
            for name in self.created & untracked:
                if name.endswith("/"):
                    continue
                path = fs_path(self.wt) / name
                if os.path.lexists(path):
                    info = path.lstat()
                    if not reparse(info) and stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                        path.unlink()
            for name in sorted(self.created, reverse=True):
                path = fs_path(self.wt) / name
                if name.endswith("/") and path.is_dir() and not any(path.iterdir()):
                    path.rmdir()
            if (no_change or isinstance(exc, RoundLimit)) and experiment and s["best_commit"] != s["baseline_head"]:
                # 已有保留的改进时，执行者判断不必再改就是收敛：拿最佳提交去验证和审查，不能把成果判成失败。
                if s["final_commit"] != s["best_commit"]:
                    raise ValueError("最佳提交与当前提交不一致，停止收尾") from exc
                note = "执行者认为已无可继续改进，提前结束实验" if no_change else "本轮超出改动上限，保留此前最佳提交"
                row.update(reason=note, early_stop=note)
                s["early_stop_reason"] = note
                s["scope"], s["diff_sha256"], _ = final_diff(self.wt, self.doc, self.opts, s["final_commit"])
                s.update(phase="verify", tree_digest=digest(strict_snapshot(self.wt)))
                self.checkpoint(note, "early_stop")
                return
            if no_change and reply.text.strip() and row.get("attempt"):
                # 执行者主动不改时，把它的理由带进结论，懒人才知道该不该重新定方案。
                said = row["attempt"].rstrip("。.!！?？；; ")
                raise Violation(f"执行者没有产生可验证的改动。执行者的说明：{said}"
                                "。如果目标或门槛不合理，请重新定方案") from exc
            raise
        row["attempt"] = extract_attempt(reply.text, scope_info=checked, changed=changed)
        title = "rework: " if s["reworks"] else "experiment: " if self.metric else "improve: "
        tip = commit(self.wt, title + self.doc["id"] + f" #{row['round']}")
        s.update(final_commit=tip, tree_digest=digest(strict_snapshot(self.wt)))
        row.update(commit=tip, scope=checked)
        s["scope"], s["diff_sha256"], _ = final_diff(self.wt, self.doc, self.opts, tip)
        if self.has_baseline:
            s.update(phase="measure", pending=row)
        else:
            row.update(kept=True, reason="范围通过，进入验证")
            s["rounds"].append(row)
            s.update(phase="verify")
        self.checkpoint("已提交本轮改动，等待检查", "round_committed")

    def experiment(self):
        s, metric = self.s, self.metric or {}
        row = s["pending"]
        guards = [self.command("guard", cmd, i) for i, cmd in enumerate(metric.get("guards", []))]
        guard_ok = all(c["ok"] for c in guards)
        test = self.check_candidate() if guard_ok else {}
        value = test.get("value") if test.get("ok") else None
        reason = "指标提取或命令失败" if guard_ok else "Guard 未通过"
        info = test.get("comparison")
        if info:
            row["comparison"] = info
        if info and info["status"] != "matched":
            value = None
            reason = info["reason"] + f"（见 {test['output']}）"
        elif guard_ok and value is None and metric.get("sampling") == benchmark.SAMPLING:
            reason = benchmark.timing_failure(test) + f"（见 {test['output']}）"
        keep = bool(not metric and info and info["status"] == "matched" and test["ok"])
        if keep:
            reason = "原版对照一致，进入独立验证"
        if value is not None:
            direction = 1 if metric["direction"] == "max" else -1
            delta = (value - s["best_value"]) * direction
            threshold = metric.get("min_delta", 0)
            if metric.get("sampling") == benchmark.SAMPLING:
                threshold = benchmark.timing_threshold(s["best_value"], s["best_mad_ms"], test["mad_ms"])
                row.update(mad_ms=test["mad_ms"], required_delta_ms=threshold)
            if row["experiment"]:
                keep = _meets_threshold(delta, threshold)
                reason = "改善达标" if keep else "未达到改善门槛"
                if "required_delta_ms" in row and not keep and delta > 0:
                    reason = "计时改善未超过门槛，可能只是运行波动"
            else:
                gain = (value - s["rounds"][0]["metric"]) * direction
                if metric.get("sampling") == benchmark.SAMPLING:
                    base = s["rounds"][0]
                    threshold = benchmark.timing_threshold(base["metric"], base["mad_ms"], test["mad_ms"])
                    row["required_delta_ms"] = threshold
                if not _meets_threshold(gain, threshold):
                    reason = "返工后未达到基线改善门槛"
                else:
                    keep = delta >= 0 or math.isclose(value, s["best_value"], rel_tol=1e-12, abs_tol=1e-12)
                    reason = "返工后指标未退化" if keep else "返工后指标退化"
        row.update(kept=keep, reason=reason, metric=value, guard_ok=guard_ok)
        if keep:
            # 容差内的返工可以成为下一轮起点，但不能逐轮降低历史最佳值。
            s.update(best_commit=row["commit"], stalled=0)
            if value is not None and delta > 0:
                s["best_value"] = value
                if "mad_ms" in row:
                    s["best_mad_ms"] = row["mad_ms"]
        else:
            check_location(self.root, self.wt, s)
            if s["best_commit"] != row["parent"] or not OID.fullmatch(s["best_commit"]):
                raise ValueError("最佳提交与本轮起点不一致，停止回退")
            git(self.wt, "reset", "--hard", s["best_commit"])
            s.update(final_commit=s["best_commit"], stalled=s["stalled"] + 1)
            s["scope"], s["diff_sha256"], _ = final_diff(self.wt, self.doc, self.opts, s["final_commit"])
        s["rounds"].append(s.pop("pending"))
        has_improvement = s["best_commit"] != s["baseline_head"]
        more = row["round"] < s["max_rounds"] and not s["reworks"]
        early_stop = ""
        pivot_note = ""
        give_up = ""
        pivoted = bool(s.get("pivoted")) or any(r.get("pivot") or r.get("fork") for r in s["rounds"])
        if has_improvement:
            if more and s["stalled"] >= self.opts["stop_after"]:
                more = False
                early_stop = f"连续 {s['stalled']} 轮没有进一步改善，已提前结束实验"
                row["early_stop"] = early_stop
                s["early_stop_reason"] = early_stop
        elif not s["reworks"] and s["stalled"] >= self.opts["pivot_after"]:
            if pivoted:
                more = False
                give_up = f"换了思路后仍连续 {s['stalled']} 轮没有突破，已停止实验"
                row["early_stop"] = give_up
                s["early_stop_reason"] = give_up
                s["give_up_reason"] = give_up
            elif more:
                stalled_n = s["stalled"]
                pivot_note = f"连续 {stalled_n} 轮没有突破，已提示换思路"
                row["pivot"] = pivot_note
                s.update(pivoted=True, pivot_pending=True, pivot_stalled=stalled_n, stalled=0)
        s.update(phase="execute" if more else "verify", tree_digest=digest(strict_snapshot(self.wt)))
        self.checkpoint((f"指标 {value}，" if value is not None else "") +
                        reason + ("，保留改动" if keep else "，已回退"), "round_done")
        if pivot_note:
            self.checkpoint(pivot_note, "pivot")
        if early_stop:
            self.checkpoint(early_stop, "early_stop")
        if give_up:
            self.checkpoint(give_up, "early_stop")
        if s["reworks"] and not keep:
            self.rework([reason, *s["feedback"]])

    def rework(self, feedback):
        s = self.s
        if s["reworks"] >= self.opts["max_rework"]:
            raise ValueError("返工次数已用尽，未通过验证或审查，不能采纳")
        s.update(reworks=s["reworks"] + 1, feedback=feedback, phase="execute")
        self.checkpoint("已记录问题，准备返工", "rework")

    def _squash_message(self):
        title = " ".join(redact(self.doc["title"]).split())
        title = re.sub(r"[\x00-\x1f\x7f]", "", title).strip()
        if len(title) > 72:
            title = title[:72].rstrip()
        return f"optiscout: {title or self.doc['id']}（计划 {self.doc['id']}）"

    def squash(self):
        """在最终验证和审查前把保留改动整理为单个提交，树对象与差异指纹保持不变。"""
        s = self.s
        base, tip = s["baseline_head"], s["final_commit"]
        if tip == base or not s.get("scope", {}).get("files"):
            return
        if self.metric and s["best_commit"] == base:
            return
        check_location(self.root, self.wt, s)
        if status(self.wt):
            raise ValueError("整理提交前独立工作树不干净，请人工核对")
        msg = self._squash_message()
        parents = git(self.wt, "rev-list", "--parents", "-n", "1", tip).split()[1:]
        subject = git(self.wt, "log", "-1", "--format=%s", tip)
        if parents == [base] and subject == msg:
            return
        safe_tree(self.wt)
        old_tree = git(self.wt, "rev-parse", tip + "^{tree}")
        old_checked, old_sha, _ = final_diff(self.wt, self.doc, self.opts, tip)
        if old_sha != s.get("diff_sha256") or old_checked != s.get("scope"):
            raise ValueError("整理提交前差异指纹不一致，已停止")
        if digest(strict_snapshot(self.wt)) != s.get("tree_digest"):
            raise Tamper("整理提交前工作树快照已变化，已停止并保留现场")
        new_tip = git(self.wt, "-c", "user.name=optiscout", "-c", "user.email=optiscout@localhost",
                      "commit-tree", old_tree, "-p", base, "-m", msg)
        git(self.wt, "update-ref", "refs/heads/" + s["branch"], new_tip, tip)
        new_tree = git(self.wt, "rev-parse", new_tip + "^{tree}")
        new_checked, new_sha, _ = final_diff(self.wt, self.doc, self.opts, new_tip)
        if (new_tree != old_tree or head(self.wt) != new_tip or status(self.wt)
                or new_sha != old_sha or new_checked != old_checked):
            raise ValueError("整理提交后树对象或差异指纹不一致，已停止")
        # 记下整理前的提交和树：指标、Guard 是在整理前测的，审查员要能看出结果同样适用于最终提交。
        s.update(final_commit=new_tip, best_commit=new_tip,
                 tree_digest=digest(strict_snapshot(self.wt)),
                 scope=new_checked, diff_sha256=new_sha,
                 squashed=dict(source=tip, tree=old_tree))
        self.checkpoint("已将保留改动整理为单个提交，准备最终验证", "commit_squashed")

    def verify(self):
        s = self.s
        self.squash()
        rows = [self.command("verify", cmd, i) for i, cmd in enumerate(self.doc["verify_commands"])]
        s["verification"] = "通过" if rows else "无自动验证，请人工验收"
        if not all(row["ok"] for row in rows):
            s["verification"] = "失败"
        if not s.get("scope", {}).get("files") or (self.metric and s["best_commit"] == s["baseline_head"]):
            if (self.comparison or (self.metric or {}).get("sampling") == benchmark.SAMPLING) and len(s["rounds"]) > 1:
                if s["final_commit"] == s["baseline_head"]:
                    s["verification"] = ("已回退，仅原版通过验证" if rows and all(r["ok"] for r in rows)
                                         else "已回退，原版验证失败" if rows else "已回退，无改动待验收")
                last = s["rounds"][-1]
                note = s.get("give_up_reason", "")
                prefix = note + "。" if note else ""
                raise ValueError(f"{prefix}第 {last['round']} 轮已回退。{last['reason']}。"
                                 "没有可保留的改进，请核对样例和各轮记录后再定方案。")
            if s.get("give_up_reason"):
                raise ValueError(f"{s['give_up_reason']}；没有可保留的改进，最终验证已执行，不提供采纳")
            raise ValueError("没有可保留的改进，最终验证已执行，不提供采纳")
        if not all(row["ok"] for row in rows):
            self.rework([row for row in rows if not row["ok"]])
        else:
            _require_comparison(self.path, self.wt, s, self.doc)
            s["phase"] = "review"
            self.checkpoint("已完成最终验证，等待交叉审查", "verification_done")

    def review(self):
        s = self.s
        checked, sha, diff = final_diff(self.wt, self.doc, self.opts, s["final_commit"])
        if sha != s["diff_sha256"] or checked != s["scope"] or status(self.wt):
            raise ValueError("验证后的差异有变化，停止审查")
        try:
            reply, _ = self.model("reviewer", diff=diff, verification=s["checks"], evidence=s)
            verdict = review_data(reply.data)
        except (TimeoutError, ValueError) as exc:
            raise ReviewInterrupted("本次只读审查未完成，可续跑重审：" + redact(exc)) from exc
        s["reviews"].append(verdict)
        s["review"] = verdict
        if verdict["conflict"]:
            s["warnings"].append("审查结论与严重问题矛盾，按返工处理")
        if verdict["verdict"] == "reject":
            raise ValueError("审查员拒绝了本次改动，请查看证据中的问题")
        if verdict["verdict"] == "rework":
            self.rework(verdict["issues"])
        else:
            s.update(status="done", phase="done")
            summary = ("改进已通过同模型独立复核，请完成人工验收后决定是否采纳。"
                       if s.get("review_mode") == "same_family_independent" else
                       "改进已通过交叉审查，请完成人工验收后决定是否采纳。")
            if self.metric and self.metric.get("sampling") == benchmark.SAMPLING:
                base = s["rounds"][0]["metric"]
                last = next(r["metric"] for r in reversed(s["rounds"]) if r["kept"])
                gain = 1 - last / base
                reduction = "超过 99.9%" if gain > 0.999 else f" {gain:.1%}"
                summary = (f"本组样例单次耗时中位数从 {benchmark.duration(base)}降至 {benchmark.duration(last)}，"
                           f"减少{reduction}。" + summary)
            if self.comparison:
                summary = differential.matched_note(s["rounds"][0]["comparison"]) + "。" + summary
            self.checkpoint(summary, "improve_done")

    def baseline(self):
        row = self.check_candidate()
        if not row["ok"]:
            if info := row.get("comparison"):
                raise ValueError(f"基线检查未通过，未派执行者。{info['reason']}。请查看 {row['output']}。")
            if self.metric and self.metric.get("sampling") == benchmark.SAMPLING:
                reason = benchmark.timing_failure(row)
                raise ValueError(f"基线检查未通过，未派执行者。{reason}。请查看 {row['output']}，核对样例后重新定方案。")
            raise ValueError("基线指标命令失败或无法提取数值，请检查计划")
        self.s.update(best_value=row.get("value"), phase="execute")
        self.s["rounds"].append(dict(round=0, metric=row.get("value"), kept=True,
                                     commit=self.s["baseline_head"], reason="基线"))
        if "mad_ms" in row:
            self.s["best_mad_ms"] = row["mad_ms"]
            self.s["rounds"][0]["mad_ms"] = row["mad_ms"]
        if "comparison" in row:
            self.s["rounds"][0]["comparison"] = row["comparison"]
        self.checkpoint("已记录基线指标" if self.metric else "已记录原版行为", "baseline_done")

    def run(self):
        self.prepare()
        s = self.s
        if s["status"] == "done":
            return result(s)
        s["status"] = "running"
        s.pop("error_type", None)
        s.pop("budget_reason", None)
        try:
            steps = dict(baseline=self.baseline, execute=self.execute, measure=self.experiment,
                         verify=self.verify, review=self.review)
            while s["status"] == "running":
                self.remaining(1)
                steps[s["phase"]]()
        except (Exception, KeyboardInterrupt) as exc:
            partial = isinstance(exc, (BudgetExceeded, KeyboardInterrupt, ReviewInterrupted))
            message = redact(exc) or "用户中断，已保留进度"
            if isinstance(exc, Tamper):
                s.setdefault("tamper_warning", {"message": message})
            if s["phase"] == "writing" and not isinstance(exc, (Tamper, Violation)):
                try:
                    check_location(self.root, self.wt, s)
                    s["interrupted_status"] = redact(status(self.wt)).replace("\0", " ")
                except (OSError, ValueError) as error:
                    s["interrupted_status"] = redact(error)
                partial = False
                message += "，写入未确认，请人工核对 HEAD 和工作区，未重派执行者"
            if isinstance(exc, BudgetExceeded) and s.get("budget_reason") in ("calls", "input_chars"):
                message = "模型预算已用完，请调高 --max-calls 或 --max-input-chars 后续跑"
            s["warnings"].append(message)
            s.update(status="partial" if partial else "failed", error_type=type(exc).__name__)
            event = "tamper_detected" if isinstance(exc, Tamper) else (
                "budget_exceeded" if isinstance(exc, BudgetExceeded) else "improve_stopped")
            self.checkpoint(message, event)
        return result(s)


def improve(run_dir, plan_id, *, cfg=None, offline=False, max_calls=None, max_input_chars=None, on_event=None):
    folder, pid = _folder(run_dir), _id(plan_id)
    if not folder.is_dir():
        raise ValueError("运行目录不存在，请先运行 optiscout plan")
    with write_lock(folder):
        state = _state(folder)
        root = check_path(Path(state["target"]).resolve())
        repository(root, folder)
        doc, md = approved(folder, pid, root)
        saved = extract_resume_options(state, folder=folder)
        cfg = cfg if cfg is not None else config(saved["config"])
        validate_improve_roles(cfg, allow_fake=True)
        fake = [cfg["roles"][r] == "fake" for r in ("executor", "reviewer")]
        if saved["dry_run"] or (not all(fake) and (offline or saved["offline"] or state.get("simulated") or any(fake))):
            raise ValueError("预演不能改进，离线或模拟记录只支持双 fake 后端，请检查配置")
        limits = settings(cfg)["budget"]
        for key in ("max_calls", "max_input_chars"):
            number(limits[key], key, integer=True, zero=True)
        budget = BudgetController(limits["max_calls"] if max_calls is None else max_calls,
                                  limits["max_input_chars"] if max_input_chars is None else max_input_chars)
        return Improvement(folder, root, doc, md, cfg, budget, on_event).run()


def replan_message(folder, pid):
    """按原候选重新定方案。必须看到新任务书并明确输入 approve 才会继续。"""
    doc, _, _ = _load(folder, pid)
    source = ("--from-patrol " + _id(doc["patrol_change_id"]) if doc.get("patrol_change_id")
              else "--only " + _id(doc["candidate_id"]))
    quoted = "'" + str(folder).replace("'", "''") + "'"
    return ("主工作区 HEAD 已变化，请在 PowerShell 重新定方案，核对新计划后输入 approve 才会继续：\n"
            f"$run = {quoted}\n"
            f"$p = optiscout plan $run {source} --json | ConvertFrom-Json\n"
            "if ($p.ok -and $p.data.id) {\n"
            "  $p.data | ConvertTo-Json -Depth 30\n"
            "  if ((Read-Host '核对命令和修改范围后输入 approve') -ceq 'approve') {\n"
            "    optiscout approve $run $p.data.id\n"
            "    if ($LASTEXITCODE -eq 0) { optiscout improve $run $p.data.id }\n"
            "  }\n"
            "}")


def require_clean(root, wt):
    dirty = []
    for label, path in (("主工作区", root), ("独立工作树", wt)):
        if names := dirty_files(path):
            dirty.append(label + " " + "、".join(names))
    if dirty:
        raise ValueError("工作区不干净，请先处理未提交的文件：" + "；".join(dirty))


def _deliver(folder, pid, *, merge, cfg, on_event):
    root = check_path(Path(read(folder / "state.json")["target"]).resolve())
    repository(root, folder)
    path = directory(folder, pid)
    s = read(plain(path / "evidence.json"))
    wt = plain(path / "worktree")
    if s["plan_id"] != pid or s["status"] == "discarded":
        raise ValueError("找不到对应的独立工作树")
    tip = s["final_commit"]
    if merge:
        if s["status"] == "adopted":
            if s.get("worktree_cleaned"):
                raise ValueError("本次改进已采纳且独立工作树已清理，无需重复操作")
            raise ValueError("本次改进已采纳，无需重复合并，可以运行 discard 清理工作树")
        check_location(root, wt, s)
        if (s["status"] != "done" or s["phase"] != "done" or s.get("tamper_warning")
                or review_data(s["review"])["verdict"] != "pass" or not s["scope"].get("ok")):
            raise ValueError("改进尚未通过验证和交叉审查，不能采纳")
        if git(root, "rev-parse", "--abbrev-ref", "HEAD") == "HEAD":
            raise ValueError("主工作区处于分离 HEAD 状态，请用 git switch 切回要采纳的分支后重试")
        if head(root) != s["baseline_head"]:
            raise ValueError(replan_message(folder, pid))
        require_clean(root, wt)
        doc, _ = approved(folder, pid, root)
        _require_comparison(path, wt, s, doc)
        verified = [c["command"] for c in s["checks"]
                    if c["kind"] == "verify" and c["commit"] == tip and c["ok"]]
        if (not s["reviews"] or s["reviews"][-1] != s["review"]
                or verified != doc["verify_commands"] or not s["calls"]
                or s["calls"][-1]["role"] != "reviewer" or not s["calls"][-1].get("ok")):
            raise ValueError("最终提交缺少对应的验证或独立审查证据")
        if (doc["content_digest"] != s["content_digest"] or doc["baseline_head"] != s["baseline_head"]
                or not s["scope"].get("files") or s["verification"] != (
                    "通过" if doc["verify_commands"] else "无自动验证，请人工验收")):
            raise ValueError("证据与批准计划或验证要求不一致")
        if cfg is None:
            cfg = config(extract_resume_options(_state(folder), folder=folder)["config"])
        checked, sha, _ = final_diff(wt, doc, settings(cfg), tip)
        if sha != s["diff_sha256"] or checked != s["scope"] or digest(strict_snapshot(wt)) != s["tree_digest"]:
            raise ValueError("最终工作树或改动指纹已变化，拒绝采纳")
        branch = git(root, "symbolic-ref", "--short", "HEAD")
        git(root, "merge-base", "--is-ancestor", doc["baseline_head"], tip)
        if head(root) != doc["baseline_head"]:
            raise ValueError(replan_message(folder, pid))
        require_clean(root, wt)
        if git(root, "rev-parse", "--abbrev-ref", "HEAD") != branch:
            raise ValueError("采纳前当前分支已切换，请检查 git status")
        git(root, "merge", "--ff-only", "--no-overwrite-ignore", tip)
        s.update(status="adopted", adopted_branch=branch, worktree_cleaned=False,
                 summary=f"已快进合并到 {branch}，未推送。可以运行 discard 清理工作树，不影响已合并的代码。")
        event = "adopted"
    else:
        if s["status"] == "adopted" and s.get("worktree_cleaned"):
            raise ValueError("独立工作树和分支已清理，已采纳的代码不受影响")
        remove_worktree(root, wt, s)
        if s["status"] == "adopted":
            target_branch = s.get("adopted_branch")
            if not target_branch:
                m = re.search(r"已快进合并到\s+([^，。\s]+)", str(s.get("summary") or ""))
                target_branch = m[1] if m else ""
            summary = (f"已采纳并快进合并到 {target_branch}（未推送），独立工作树和分支已清理"
                       if target_branch else "已采纳并快进合并（未推送），独立工作树和分支已清理")
            s.update(status="adopted", worktree_cleaned=True, worktree="", summary=summary)
            event = "worktree_cleaned"
        else:
            s.update(status="discarded", worktree_cleaned=True, worktree="",
                     summary="已删除本次独立工作树和分支，保留审查证据。")
            event = "discarded"
    publish(folder, s, event, on_event)
    return result(s)


def _delivery(run_dir, plan_id, merge, cfg, on_event):
    folder, pid = _folder(run_dir), _id(plan_id)
    if not folder.is_dir():
        raise ValueError("运行目录不存在")
    with write_lock(folder):
        return _deliver(folder, pid, merge=merge, cfg=cfg, on_event=on_event)


def adopt(run_dir, plan_id, *, cfg=None, on_event=None, cleanup=False):
    delivered = _delivery(run_dir, plan_id, True, cfg, on_event)
    if cleanup:
        try:
            return discard(run_dir, plan_id, on_event=on_event)
        except (OSError, ValueError, Tamper) as exc:
            delivered["cleanup_error"] = redact(exc)
            delivered["summary"] = "已采纳，清理未完成。请检查独立工作树后再清理。"
    return delivered


def discard(run_dir, plan_id, *, on_event=None):
    return _delivery(run_dir, plan_id, False, None, on_event)
