"""Desktop-only control plane. Capabilities are bound to this process and never persisted."""
from __future__ import annotations

import copy
import hmac
import json
from pathlib import Path
import re
import secrets
import threading
import time
from urllib.parse import unquote

from . import folder_fix
from .autoconfig import build_local_config, detect_environment
from .backends import Backend
from .common import ROLE_GROUPS, ROOT, check_path, config, digest, merge, read, resolve_role, save, validate_config, write_lock
from .evidence import directory, plain
from .improve import adopt, discard, settings
from .jobs import Job
from .pipeline import new_run
from .plan import _digest, _load, plan, plan_command_items
from .privacy import redact, safe_data
from .providers import ADAPTERS, credential_path, endpoint, key_for, private_write
from .worktree import final_diff

CLI = {"codex_exec", "claude", "gemini", "antigravity", "magpie"}
ROLES = {"scout_analyst", "fixer", "reviewer"}


def new_token():
    return secrets.token_urlsafe(32)


def git_preview(raw, paths):
    """Use Git's NUL-delimited scope for filenames, not locale-dependent quoted headers."""
    chunks = [c for c in re.split(r"(?m)(?=^diff --git )", raw) if c]
    names = list(paths)
    diffs = []
    for i, chunk in enumerate(chunks):
        lines = chunk.splitlines()
        name = names[i] if len(names) == len(chunks) else lines[0].removeprefix("diff --git ")
        start = next((j for j, row in enumerate(lines) if row.startswith("@@ ")), len(lines))
        diffs.append(dict(file=redact(name), diff=redact(chunk),
                          added=sum(s.startswith("+") for s in lines[start:]),
                          deleted=sum(s.startswith("-") for s in lines[start:])))
    return diffs


def provider_view(cfg, detected=None):
    if detected is None:
        detected = detect_environment()
    rows = []
    for name in sorted(CLI | set(ADAPTERS)):
        options = cfg["backends"].get(name, {})
        row = dict(name=name, model=options.get("model", ""), configured=False,
                   available=bool(detected.get(name, {}).get("available")))
        if name in ADAPTERS:
            try:
                row["base_url"] = endpoint(options.get("base_url") or ADAPTERS[name].base)
                key = key_for(name, options)
                row["key_hint"] = "…" + key[-4:] if len(key) > 4 else ""
                # Use the same model and credential rules as the actual request.
                ADAPTERS[name](options)
                row["configured"] = True
            except (ValueError, RuntimeError, OSError):
                pass
        elif name == "magpie":
            from .backends import magpie_url
            try:
                row["base_url"] = magpie_url(options)
                row["configured"] = bool(row["model"])
            except ValueError:
                pass
        else:
            row["configured"] = row["available"]
        rows.append(row)
    recommended, _ = build_local_config(detected)
    return dict(providers=rows, recommended=(recommended or {}).get("roles", {}),
                roles={k: resolve_role(cfg, t)[0] for k, t in (
                    ("scout_analyst", "analyst"), ("fixer", "executor"), ("reviewer", "reviewer"))})


def parse_settings(name, body):
    settings = body.get("settings", {})
    if name not in set(ADAPTERS) | CLI or not isinstance(settings, dict):
        raise ValueError("通道或设置无效")
    allowed = {"model", "max_output_tokens"}
    if name in ADAPTERS:
        allowed |= {"base_url", "stream", "api_key"}
    if name == "magpie":
        allowed |= {"base_url", "effort"}
    if set(settings) - allowed:
        raise ValueError("不支持的模型设置项")
    clean = dict(settings)
    key = clean.pop("api_key", None)
    if key is not None and (not isinstance(key, str) or not key or not key.isascii() or
                            len(key) > 4096 or not key.isprintable() or any(c.isspace() for c in key)):
        raise ValueError("密钥格式无效")
    if "base_url" in clean:
        clean["base_url"] = endpoint(clean["base_url"])
    for field in ("model", "effort"):
        if field in clean and (not isinstance(clean[field], str) or not re.fullmatch(
                r"[\w][\w./:@,+-]{0,159}", clean[field])):
            raise ValueError("模型或档位名称无效")
    if "stream" in clean and type(clean["stream"]) is not bool:
        raise ValueError("stream 必须是布尔值")
    if "max_output_tokens" in clean and (type(clean["max_output_tokens"]) is not int or clean["max_output_tokens"] < 1):
        raise ValueError("输出上限无效")
    return clean, key


class DesktopApi:
    def __init__(self, cfg, token=None, *, config_path=None):
        self.cfg = cfg
        self.token = token or new_token()
        self.config_path = config_path or Path.home() / ".optiscout/config.local.json"
        self.jobs, self.runs, self.fixes, self.tokens = {}, {}, {}, {}
        self.lock = threading.RLock()
        self.jobs_lock = threading.Lock()
        self.closed = False
        self.defaults = None

    def _first_use(self, detected=None):
        """Use the same provider choices in the form, confirmation and job."""
        if self.defaults is not None or self.config_path.exists() or self.cfg["roles"].get("analyst") != "codex_exec":
            return
        patch, _ = build_local_config(detect_environment() if detected is None else detected)
        self.defaults = patch or {}
        if patch:
            merge(self.cfg, copy.deepcopy(patch))
            for alias, group in ROLE_GROUPS.items():
                self.cfg["roles"][alias] = self.cfg["roles"][group]

    def authorized(self, supplied):
        return (not self.closed and isinstance(supplied, str) and supplied.isascii()
                and hmac.compare_digest(supplied, self.token))

    def close(self):
        with self.lock:
            self.closed = True
            self.tokens.clear()
            with self.jobs_lock:
                jobs = list(self.jobs.values())
        for job in jobs:
            if not job.finished.is_set():
                job.cancel()

    def ticket(self, action, binding):
        now = time.monotonic()
        self.tokens = {k: v for k, v in self.tokens.items() if v[2] > now and v[:2] != (action, binding)}
        token = new_token()
        self.tokens[token] = action, binding, now + 300
        return token

    def consume(self, supplied, action, binding):
        row = self.tokens.pop(supplied, None) if isinstance(supplied, str) else None
        if not row or row[:2] != (action, binding) or row[2] <= time.monotonic():
            raise PermissionError("确认已过期或参数发生变化，请重新确认")

    def confirm(self, action, body, summary):
        cleaned = {k: v for k, v in body.items() if k != "confirm_token"}
        binding = digest([cleaned, self.cfg])
        if "confirm_token" not in body:
            return dict(status="needs_confirmation", summary_zh=summary, confirm_token=self.ticket(action, binding))
        self.consume(body["confirm_token"], action, binding)

    def provider(self, body, *, save_config):
        name = body.get("name")
        if name == "fake" and not save_config and self.cfg["roles"].get("analyst") == "fake":
            return dict(ok=True, latency_ms=0, model_used="fake", message_zh="离线模拟通过", fix_hint_zh="")
        options, key = parse_settings(name, body)
        merged = dict(self.cfg["backends"].get(name, {}), **options)
        if name == "magpie":
            from .backends import magpie_url
            magpie_url(merged)
            if not merged.get("model"):
                raise ValueError("请填写模型名称")
        def changed_endpoint(previous):
            if name not in ADAPTERS or "base_url" not in options:
                return False
            previous_url = previous.get("base_url") or ADAPTERS[name].base
            return options["base_url"] != previous_url.rstrip("/")

        if not save_config:
            if changed_endpoint(self.cfg["backends"].get(name, {})):
                merged.pop("api_key", None)
                merged.pop("api_key_env", None)
            start = time.monotonic()
            try:
                if name in ADAPTERS:
                    if key:
                        merged["api_key"] = key
                    ok = bool(ADAPTERS[name](merged).invoke("Reply OK.", 20))
                    info = "连接成功"
                else:
                    ok, info = Backend(name, merged).check()
            except (OSError, ValueError, RuntimeError) as exc:
                ok, info = False, redact(exc)[:200]
            return dict(ok=ok, latency_ms=round((time.monotonic() - start) * 1000),
                        model_used=merged.get("model", ""), message_zh=info,
                        fix_hint_zh="" if ok else "请检查服务地址、模型名称和登录状态。")
        roles = body.get("roles", {})
        if not isinstance(roles, dict) or set(roles) - ROLES or not set(roles.values()) <= set(ADAPTERS) | CLI:
            raise ValueError("请按体检、试改和复核选择通道")
        path = self.config_path
        with write_lock(path.parent):
            patch = read(path) if path.exists() else copy.deepcopy(self.defaults or {})
            patch.pop("schema_version", None)
            dest = patch.setdefault("backends", {}).setdefault(name, {})
            if changed_endpoint(dest):
                dest.pop("api_key_env", None)
                dest.pop("api_key", None)
            dest.update(options)
            if key:
                dest.pop("api_key", None)
                dest.pop("api_key_env", None)
            current = patch.setdefault("roles", {})
            for group, aliases in (("scout_analyst", ("analyst", "scout", "judge", "compare", "patrol_judge", "web")),
                                   ("fixer", ("planner", "executor"))):
                if group in roles:
                    for alias in aliases:
                        current.pop(alias, None)
            current.update(roles)
            next_cfg = merge(read(ROOT / "config.default.json"), patch)
            if "codex_script" in next_cfg["roles"].values():
                next_cfg["backends"].setdefault("codex_script", {"sandbox": "read"})
            validate_config(next_cfg)
            if key:
                base = dest.get("base_url") or ADAPTERS[name].base
                private_write(credential_path(name, base), key.encode())
            save(path, **patch)
            updated = config(path)
            self.cfg.clear()
            self.cfg.update(updated)
        return provider_view(self.cfg)

    def analyze(self, body):
        path = Path(body.get("target", ""))
        if not path.is_absolute() or not path.is_dir():
            raise ValueError("请选择存在的绝对目录")
        root = check_path(path.resolve())
        goal = body.get("goal", "audit")
        if goal not in ("speed", "libs", "audit") or type(body.get("allow_network", False)) is not bool:
            raise ValueError("分析目标或联网选项无效")
        network = body.get("allow_network", False)
        cmd = body.get("profile_cmd")
        if cmd is not None and (goal != "speed" or not network or not isinstance(cmd, str) or not cmd.strip()
                                or any(c in cmd for c in "\0\r\n") or redact(cmd) != cmd):
            raise ValueError("请为性能分析提供一条可核对的单行测速命令")
        if network:
            self._first_use()
            challenge = self.confirm("analyze", body, f"分析 {root}，可能外发源码并消耗额度。" +
                                     (f"还将在项目中执行 {cmd}" if cmd else ""))
            if challenge:
                return challenge
        cfg = copy.deepcopy(self.cfg)
        if not network and cfg["roles"].get("executor") == "fake":
            cfg["desktop_edits"] = True
        folder = new_run(cfg, root)
        opts = dict(target=str(root), offline=not network, goal=goal, profile_cmd=cmd, baseline=bool(cmd))
        job = Job(dict(action="analyze", folder=str(folder), config=cfg, options=opts))
        with self.jobs_lock:
            self.jobs[job.id] = job
        self.runs[folder.name] = dict(job=job, folder=folder, cfg=cfg, offline=not network, root=root)
        return job.view()

    def prepare(self, body):
        record = self.runs.get(body.get("run_id"))
        if not record and body.get("run_dir"):
            record = next((r for r in self.runs.values() if str(r["folder"]) == body["run_dir"]), None)
        if not record or record["job"].status != "done":
            raise ValueError("请先完成本次桌面会话中的检查")
        folder, cfg = record["folder"], record["cfg"]
        if Path(read(folder / "state.json")["target"]).resolve() != record["root"]:
            raise ValueError("目标项目已经变化")
        candidate = body.get("candidate_id")
        if not isinstance(candidate, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", candidate):
            raise ValueError("候选编号无效")
        if not record["offline"]:
            challenge = self.confirm("prepare", body, "把已选建议和依据发送给方案模型，可能消耗额度。")
            if challenge:
                return challenge
        doc = plan(folder, only=candidate, cfg=cfg, offline=record["offline"])
        pid = doc["id"]
        mode = "git_worktree" if doc.get("baseline_head") else "local_backup_copy"
        fix = dict(**record, doc=doc, mode=mode, status="prepared")
        self.fixes[folder.name, pid] = fix
        binding = digest([str(folder), pid, doc["content_digest"]])
        return dict(run_id=folder.name, plan_id=pid, confirm_token=self.ticket("fix", binding),
                    title_zh=doc["title"], summary_zh=doc["goal"], files_to_touch=doc["files"],
                    allowed_scope=doc["allowed_scope"], workspace_mode=mode,
                    allow_delete=doc.get("allow_delete", []), has_comparison=bool(doc.get("comparison")),
                    content_digest=doc["content_digest"], target=str(record["root"]),
                    commands_to_run=[dict(cmd=c, explain_zh=n or k) for k, c, n in plan_command_items(doc)],
                    risks_zh=doc.get("warnings", []) + doc["prohibitions"],
                    manual_acceptance=doc.get("manual_acceptance", []))

    def fix(self, run_id, pid):
        fix = self.fixes.get((run_id, pid))
        if not fix:
            raise ValueError("请先在当前会话生成方案")
        folder = fix["folder"]
        doc, _, md = _load(folder, pid)
        if (_digest(doc, md) != fix["doc"]["content_digest"] or
                Path(read(folder / "state.json")["target"]).resolve() != fix["root"]):
            raise ValueError("方案或目标已经变化")
        return fix

    def run(self, body):
        pid = body.get("plan_id")
        fix = self.fix(body.get("run_id"), pid)
        folder, doc = fix["folder"], fix["doc"]
        self.consume(body.get("confirm_token"), "fix", digest([str(folder), pid, doc["content_digest"]]))
        if fix["status"] != "prepared":
            raise ValueError("方案已经执行")
        job = Job(dict(action="fix", folder=str(folder), config=fix["cfg"], doc=doc,
                       mode=fix["mode"], offline=fix["offline"]))
        with self.jobs_lock:
            self.jobs[job.id] = job
        fix.update(job=job, status="running")
        return job.view()

    def result(self, run_id, pid):
        fix = self.fix(run_id, pid)
        job, folder, doc = fix["job"], fix["folder"], fix["doc"]
        if fix["status"] == "prepared":
            # 看方案可能超过五分钟。重新签发确认令牌，仍绑定同一份方案，不必花额度重写。
            return dict(job.view(), status="prepared", content_digest=doc["content_digest"],
                        confirm_token=self.ticket("fix", digest([str(folder), pid, doc["content_digest"]])))
        if job.status != "done" and fix["status"] != "discarded":
            return dict(job.view(), status=job.status)
        if fix["status"] in ("discarded", "rolled_back", "applied"):
            if fix["status"] == "applied" and fix["mode"] == "local_backup_copy":
                fix["delivery"]["rollback_token"] = self.ticket("rollback", fix["binding"])
            return dict(status=fix["status"], **fix.get("delivery", {}))
        path = directory(folder, pid)
        git_mode = fix["mode"] == "git_worktree"
        data = read(plain(path / ("evidence.json" if git_mode else "folder-result.json")))
        if (data.get("status") != "done" or data.get("review", {}).get("verdict") != "pass" or
                data.get("content_digest") != doc["content_digest"] or data.get("tamper_warning")):
            raise ValueError("结果未能通过完整性检查")
        if git_mode:
            checked, sha, raw = final_diff(path / "worktree", doc, settings(fix["cfg"]), data["final_commit"])
            if sha != data["diff_sha256"]:
                raise ValueError("差异已经变化，请重新试改")
            diffs = git_preview(raw, checked["files"])
        else:
            if Path(data["target"]).resolve() != fix["root"]:
                raise ValueError("目标项目已经变化")
            diffs = folder_fix.preview(folder, doc, fix["cfg"], data)
        metrics = [r["metric"] for r in data.get("rounds", []) if r.get("kept") and r.get("metric") is not None]
        metric = doc.get("metric", {})
        comparison = None
        if len(metrics) > 1:
            first, last = metrics[0], metrics[-1]
            comparison = dict(before=first, after=last, unit="ms" if metric.get("sampling") else metric.get("unit"),
                              delta_pct=100 * (last - first) / abs(first) if first else None, measured_by=metric["command"])
        notes = {c: n or k for k, c, n in plan_command_items(doc)}
        checks = [dict(explain_zh=notes.get(c["command"], c["command"]), ok=c["ok"],
                       duration_s=c["seconds"], log_tail=redact(c.get("summary", ""))[-1200:]) for c in data["checks"]]
        review = dict(data["review"], review_mode=data.get("review_mode"), summary_zh=data.get("summary", "独立复核通过"))
        binding = digest([run_id, pid, data])
        fix.update(status="ready_to_apply", evidence=data, binding=binding)
        return dict(status="ready_to_apply", diffs=diffs, checks=checks, metrics_compare=comparison,
                    review=review, apply_token=self.ticket("apply", binding))

    def deliver(self, action, body):
        pid = body.get("plan_id")
        fix = self.fix(body.get("run_id"), pid)
        folder, cfg, doc = fix["folder"], fix["cfg"], fix["doc"]
        git_mode = fix["mode"] == "git_worktree"
        if action == "discard":
            if not fix["job"].finished.is_set() or fix["status"] in ("applied", "rolled_back", "discarded"):
                raise ValueError("当前不能放弃此任务")
            if git_mode and fix["status"] != "prepared" and (directory(folder, pid) / "evidence.json").is_file():
                discard(folder, pid)
            elif not git_mode and fix["status"] != "prepared":
                proposed = plain(directory(folder, pid) / "proposed")
                for name in doc["files"]:
                    from .plan import _path
                    item = _path(proposed, name)
                    if item.is_file() and item.stat().st_nlink == 1:
                        item.unlink()
            fix.update(status="discarded")
            return {"status": "discarded"}
        expected = "applied" if action == "rollback" else "ready_to_apply"
        if fix["status"] != expected or (action == "rollback" and git_mode):
            raise ValueError("当前不能执行该操作")
        self.consume(body.get(action + "_token"), action, fix["binding"])
        if git_mode:
            data = read(plain(directory(folder, pid) / "evidence.json"))
            if digest([folder.name, pid, data]) != fix["binding"]:
                raise ValueError("证据已变化，请重新检查")
            delivered = adopt(folder, pid, cfg=cfg, cleanup=True)
            fix["delivery"] = dict(worktree_cleaned=delivered.get("worktree_cleaned", False),
                                   summary_zh=delivered["summary"])
        else:
            with write_lock(folder):
                fix["evidence"] = folder_fix.apply(folder, doc, cfg, fix["evidence"], rollback=action == "rollback")
            fix["delivery"] = ({"rollback_token": self.ticket("rollback", fix["binding"])}
                               if action == "apply" else {})
        fix["status"] = "applied" if action == "apply" else "rolled_back"
        return dict(status=fix["status"], **fix["delivery"])

    def dispatch(self, method, path, body, supplied=None):
        if not self.authorized(supplied):
            raise PermissionError("缺少或无效的桌面会话令牌")
        if not isinstance(body, dict):
            raise ValueError("请求必须是 JSON 对象")
        # A slow planner or provider test must not block progress or cancellation of other jobs.
        job_path = re.fullmatch(r"/api/v2/jobs/([a-f0-9]{32})(/cancel)?", path)
        if job_path and method == ("POST" if job_path[2] else "GET"):
            with self.jobs_lock:
                job = self.jobs[job_path[1]]
            return job.cancel() if job_path[2] else job.view()
        with self.lock:
            if self.closed:
                raise PermissionError("桌面会话已关闭")
            if method == "GET":
                if path == "/api/v2/providers":
                    detected = detect_environment()
                    self._first_use(detected)
                    return provider_view(self.cfg, detected)
                if found := re.fullmatch(r"/api/v2/fixes/([^/]+)/([^/]+)/result", path):
                    return self.result(*map(unquote, found.groups()))
            if method == "POST":
                if path in ("/api/v2/providers/save", "/api/v2/providers/test"):
                    return self.provider(body, save_config=path.endswith("/save"))
                if path == "/api/v2/jobs/analyze":
                    return self.analyze(body)
                if path == "/api/v2/fixes/prepare":
                    return self.prepare(body)
                if path == "/api/v2/fixes/run":
                    return self.run(body)
                if found := re.fullmatch(r"/api/v2/fixes/(apply|discard|rollback)", path):
                    return self.deliver(found[1], body)
        raise LookupError("没有这个桌面接口")
