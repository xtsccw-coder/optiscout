"""阶段边界、断点和调用记录。"""
import json
import tempfile
from dataclasses import dataclass, fields, replace
from datetime import datetime
from pathlib import Path
from typing import Callable

from .backends import AccountIssue, Backend, repair_prompt
from .budget import BudgetController, BudgetExceeded
from .common import check_path, config, digest, number, prompt, read, resolve_role, save, validate_config
from .privacy import Sanitizer, redact, safe_data
from .records import (build_resume_cmd, event_rows, extract_resume_options, list_runs, load_run_state,
                      optional, read_events, record_root)
from .report import build_report_data, markdown
from .scan import analyst_profile, assign_id, baseline, excerpts, extract_remotes, files, git, profile, symbol_outline, verify
from .snapshot import diff_snapshots, snapshot_target
from .scout import scout
from .search import Search

STAGES = ("scan", "scout", "report")


@dataclass
class RunOptions:
    command: str = "run"
    target: str | None = "."
    config: str | None = None
    run_dir: str | None = None
    only: str | None = None
    max_candidates: int | None = None
    offline: bool = False
    dry_run: bool = False
    goal: str = "audit"
    profile_cmd: str | list[str] | None = None
    baseline: bool = False
    test: str | None = None
    bench: str | None = None
    timeout: float | None = None
    json_output: bool = False
    verbose_md: bool = False
    on_event: Callable[[dict], None] | None = None

    @classmethod
    def for_probe(cls, provider: str, query: str, **kwargs) -> "RunOptions":
        options = cls(command="probe", **kwargs)
        options._probe = (provider, query)
        return options

    @classmethod
    def from_args(cls, args) -> "RunOptions":
        options = cls(**{f.name: getattr(args, f.name) for f in fields(cls) if hasattr(args, f.name)})
        if options.command == "probe":
            options._probe = (getattr(args, "provider", None), getattr(args, "query", None))
        return options


def now():
    return datetime.now().isoformat(timespec="seconds")


def new_run(cfg, root):
    parent = record_root(cfg)
    name = datetime.now().strftime("%Y-%m-%d_%H%M%S_") + (root.name or "project")
    for n in range(1000):
        path = parent / (name if not n else f"{name}_{n}")
        try:
            path.mkdir(parents=True)
            return path
        except FileExistsError:
            continue
    raise ValueError("无法创建独立运行目录")


class Pipeline:
    def __init__(self, options, cfg, *, budget=None):
        self.budget = budget or BudgetController()
        args = options if isinstance(options, RunOptions) else RunOptions.from_args(options)
        if args.goal not in ("audit", "speed", "libs"):
            raise ValueError("goal 必须为 speed、libs 或 audit")
        if args.profile_cmd and (args.goal != "speed" or not args.baseline):
            raise ValueError("测速命令必须指定 speed 并显式同意执行基线")
        self.args = self.options = args
        self.cfg = cfg
        validate_config(cfg)
        if args.command not in (*STAGES, "run", "probe", "patrol", "plan"):
            raise ValueError("该命令尚未开放")
        self.limit = args.max_candidates if args.max_candidates is not None else cfg["max_candidates"]
        number(self.limit, "max_candidates", integer=True, zero=True)
        if args.timeout is not None:
            number(args.timeout, "timeout")
        existing = args.command in ("scout", "report", "plan")
        if args.command != "probe":
            if args.target is None or not str(args.target).strip():
                raise ValueError("运行目录不能为空" if existing else "目标目录不能为空")
        root = check_path(Path(args.target or ".").resolve()) if not existing else None
        if root and not root.is_dir():
            raise ValueError("目标目录不存在")
        path = args.run_dir or (args.target if existing else None)
        self._ephemeral = None
        if args.command == "probe" and not path:
            self._ephemeral = tempfile.TemporaryDirectory(prefix="optiscout-probe-")
            self.folder = Path(self._ephemeral.name).resolve()
        else:
            self.folder = Path(path).resolve() if path else new_run(cfg, root)
        check_path(self.folder)
        if self.folder == root:
            raise ValueError("运行目录不能等于目标目录")
        state_path = self.folder / "state.json"
        if state_path.is_file():
            self.state = read(state_path)
            if (self.state.get("kind") == "probe") != (args.command == "probe"):
                raise ValueError("试查和项目运行必须使用不同目录")
            if args.command != "plan" and (self.state.get("kind") == "patrol") != (args.command == "patrol"):
                raise ValueError("巡逻与普通运行必须使用不同目录")
            self.state.pop("schema_version")
            if root and str(root) != self.state["target"]:
                raise ValueError("运行目录对应了不同的目标")
            root = Path(self.state["target"])
            saved = extract_resume_options(self.state, vars(args), folder=self.folder)
            saved_opts = self.state.get("run_options")
            if isinstance(saved_opts, dict) and saved_opts.get("dry_run"):
                self.state["dry"] = True
            # 必须在判断 preview/ 和写回状态之前恢复限制。保留 probe 的附加参数。
            if args.dry_run != saved["dry_run"] or args.offline != saved["offline"]:
                args = replace(args, dry_run=saved["dry_run"], offline=saved["offline"])
                if args.command == "probe":
                    args._probe = self.options._probe
                self.args = self.options = args
        elif existing:
            raise ValueError("找不到运行记录")
        else:
            self.state = dict(target=str(root), stages={})
        self.root = check_path(root)
        if root.is_relative_to(self.folder):
            raise ValueError("运行目录不能包含目标目录")
        self.input_dir = self.folder
        self.input_state = self.state
        if args.dry_run and state_path.exists() and not self.state.get("dry"):
            self.folder = self.folder / "preview"
            self.state = dict(target=str(root), stages={}, preview_of=str(self.input_dir))
        self.folder.mkdir(parents=True, exist_ok=True)
        for name in ("calls", "search_cache"):
            (self.folder / name).mkdir(exist_ok=True)
        self.state["dry"] = args.dry_run
        self.models = {k: Backend(k, v, self.folder / "calls", role_options=cfg.get("role_options"))
                       for k, v in cfg["backends"].items()}
        for backend in self.models.values():
            # 由流水线发起重试，逐次执行独立的快照检查。
            backend.json_repair_retry = False
        self.probe_data = None
        self.scope = args.only
        self.serial = 0
        self.retry_stage = False
        self.seq = max((e["seq"] for e in event_rows(self.folder)), default=0)
        self.state.setdefault("created", now())
        self.state.setdefault("head", None)
        self.state.setdefault("project_key", None)
        self.state.setdefault("tamper_warning", None)
        self.state.setdefault("kind", args.command if args.command in ("probe", "patrol") else "run")
        saved_opts = self.state.get("run_options") if isinstance(self.state.get("run_options"), dict) else {}
        if args.command in ("run", "probe") or not saved_opts:
            self.state["run_options"] = dict(
                offline=bool(args.offline),
                dry_run=bool(args.dry_run),
                config=str(Path(args.config).resolve()) if args.config else None,
                only=args.only,
                max_candidates=args.max_candidates,
            )
        else:
            merged_opts = dict(saved_opts)
            if args.offline:
                merged_opts["offline"] = True
            if args.dry_run:
                merged_opts["dry_run"] = True
            if args.config:
                merged_opts["config"] = str(Path(args.config).resolve())
            if args.command == "scan" and args.max_candidates is not None:
                merged_opts["max_candidates"] = args.max_candidates
            self.state["run_options"] = merged_opts
        self.state.update(project_name=redact(root.name), status="running", current_stage=None,
                          finished=None, error=None, model_usage=None, progress=dict(stage_index=0, stage_total=3,
                          current=0, total=3, label="准备运行"))
        web_name, web_options = resolve_role(cfg, "web")
        self.fake_web = web_name == "fake"
        if self.fake_web:
            web_options = [web_options.get("script", {}).get("web"), web_options.get("model"),
                           web_options.get("effort")]
        self.web_identity = digest([web_name, web_options])
        if args.command == "probe":
            provider = getattr(args, "_probe", (None,))[0]
            self.state["simulated"] = self.fake_web if provider == "web" else "fixtures" in cfg["search"]
        else:
            simulated = ("fixtures" in cfg["search"] or
                         any(resolve_role(cfg, r)[0] == "fake" for r in ("analyst", "judge", "scout", "compare")) or
                         ("web" in cfg["search"]["providers"] and self.fake_web))
            if args.command == "patrol":
                simulated |= resolve_role(cfg, "patrol_judge")[0] == "fake"
            if args.command in ("scout", "report", "plan"):
                simulated |= bool(self.state.get("simulated"))
            self.state["simulated"] = simulated

    def _backend_identity(self, role):
        name, options = resolve_role(self.cfg, role)
        if name == "fake":
            options = {role: options.get("script", {}).get(role)}
        return name, options

    def stage_options(self, stage):
        cfg, args = self.cfg, self.args
        folder = self.folder if args.command == "run" else self.input_dir
        backend = self._backend_identity

        common = [self.limit, args.dry_run, args.goal, args.profile_cmd]
        if stage == "probe":
            return digest([*common, args.offline, getattr(args, "_probe", None), self.web_identity])
        if stage == "scan":
            return digest([*common, backend("analyst"), cfg["max_file_bytes"], cfg["source_chars"],
                           args.offline, args.baseline, cfg["baseline"] if args.baseline else None,
                           args.test, args.bench, args.timeout])
        meta = optional(folder / "profile.json")
        data = optional(folder / "candidates.json") or {}
        if stage == "scout":
            # feature_gaps 和 reference_set 是本阶段写回的派生数据。
            return digest([*common, backend("scout"), backend("compare"), backend("judge"), cfg["search"],
                           self.web_identity if "web" in cfg["search"]["providers"] else None,
                           cfg["private_terms"], cfg["public_terms"], cfg["max_feature_gaps"],
                           cfg["judge_batch_size"], self.scope, args.offline, meta, data.get("candidates")])
        # 旧版报告会推荐只有占位说明的卡片。仅重新汇总本地数据，不重复调用评审。
        return digest(["assessment-v2", *common, self.scope, meta, data, optional(folder / "references.json"),
                       optional(folder / "queries.json")])

    def store(self):
        self.state["updated"] = now()
        save(self.folder / "state.json", **self.state)

    def log(self, message):
        with (self.folder / "log.txt").open("a", encoding="utf8") as f:
            f.write(f"{now()} {redact(message)}\n")

    def event(self, event, message, *, current=None, total=None, **data):
        self.seq += 1
        progress = self.state["progress"]
        if current is not None:
            progress.update(current=current, total=total, label=message)
            self.store()
        row = safe_data(dict(ts=now(), seq=self.seq, stage=self.state.get("current_stage"), event=event,
                             message=message, current=progress["current"], total=progress["total"], data=data))
        path = self.folder / "events.jsonl"
        with path.open("a+b") as stream:
            if stream.tell():
                stream.seek(-1, 2)
                if stream.read(1) != b"\n":
                    stream.write(b"\n")
            stream.write((json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n").encode("utf8"))
            stream.flush()
        if self.args.on_event:
            try:
                self.args.on_event(row)
            except Exception:
                self.log("事件订阅方处理失败")

    def search_event(self, provider, query):
        self.event("search_query", "发起检索" if query else "检索词已拦截", provider=provider)

    def progress(self, current, total):
        self.event("candidate_progress", f"正在评审参考方案（{current}/{total}）", current=current, total=total)

    def guarded_call(self, backend, message, cwd, role):
        self.event("model_start", "开始模型调用", role=role, input_chars=len(message))
        from .providers import ADAPTERS
        guard = backend.name not in ADAPTERS
        before = snapshot_target(self.root, self.folder, metadata_only=True) if guard else None
        try:
            result = backend.call(message, cwd=cwd, role=role, mode="web" if role == "web" else "read",
                                  timeout=self.cfg["search"].get("web_timeout", self.cfg["timeout"])
                                  if role == "web" else self.cfg["timeout"], expect_json=True)
        except (Exception, KeyboardInterrupt):
            self.event("model_failed", "模型调用异常中止", role=role)
            raise
        finally:
            diff = diff_snapshots(before, snapshot_target(self.root, self.folder, metadata_only=True)) if guard else {"changed": False}
            if diff.pop("changed"):
                changed = sorted(set(diff["added"] + diff["modified"] + diff["deleted"]))
                self.state["tamper_warning"] = dict(stage=self.state.get("current_stage"), role=role,
                                                    changed=changed, **diff)
                self.store()
                msg = f"{role} 只读调用期间目标发生变动，已保留现场，未自动回滚"
                self.log(msg)
                self.event("tamper_detected", msg, role=role, count=len(changed))
                self.event("model_failed", "只读调用结果已作废", role=role)
                raise RuntimeError(msg + "。涉及 " + ("、".join(changed[:8]) or "Git 状态")) from None
        self.event("model_done" if result.ok else "model_failed",
                   "模型调用完成" if result.ok else "模型调用失败", role=role)
        return result

    def invoke(self, backend, role, message):
        self.budget.reserve(message)
        if role == "web":
            with tempfile.TemporaryDirectory(prefix="optiscout-web-") as tmp:
                work = Path(tmp).resolve()
                if work.is_relative_to(self.root) or work.is_relative_to(self.folder):
                    raise RuntimeError("无法建立独立网页搜索目录")
                original = backend.calls
                backend.calls = work
                try:
                    result = self.guarded_call(backend, message, work, role)
                    if result.raw_file:
                        raw = Path(result.raw_file).resolve()
                        if raw.parent == work and raw.is_file():
                            data = safe_data(read(raw))
                            data.pop("schema_version", None)
                            save(self.folder / "calls" / raw.name, **data)
                    return result
                finally:
                    backend.calls = original
        work = self.root if role == "analyst" else self.folder / "calls" / "work"
        if role != "analyst":
            work.mkdir(exist_ok=True)
        return self.guarded_call(backend, message, work, role)

    def model(self, role, data):
        name, options = resolve_role(self.cfg, role)
        message = prompt(role, data)
        self.serial += 1
        if self.args.dry_run or name == "none" or (self.args.offline and name != "fake"):
            path = self.folder / "calls" / f"{self.serial:03}-{role}.prompt.md"
            if role != "web":
                path.write_text(message, encoding="utf8")
            return {}
        if name == "fake":
            options = options.get("script", {}).get(role)
        key = digest([name, options, role, message])
        checkpoint = self.folder / "calls" / f"{key}.answer.json"
        if self.retry_stage and role != "web" and checkpoint.is_file():
            self.event("model_reuse", "复用已完成答卷", role=role)
            return read(checkpoint)["data"]
        backend = self.models[name]
        result = self.invoke(backend, role, message)
        repaired = (not result.ok and name != "fake" and self.cfg["json_repair_retry"]
                    and result.error.startswith("响应 JSON 格式错误"))
        if repaired:
            result = self.invoke(backend, role, repair_prompt(result.text))
        if not result.ok:
            self.log(f"{role} 调用失败")
            retry = "已尝试一次格式修复" if repaired else "未自动重试"
            if result.account_issue:
                raise AccountIssue(f"{result.error}已停止，{retry}。")
            raise RuntimeError(f"{role} {result.error}，已停止，{retry}")
        if role != "web":
            save(checkpoint, data=safe_data(result.data))
        return result.data

    def selected(self, items):
        if self.scope:
            items = [c for c in items if c.get("id") == self.scope]
            if not items:
                raise ValueError("找不到指定候选编号")
        return items[:self.limit]

    def emit(self, name, title, data):
        save(self.folder / (name + ".json"), **data)
        if self.args.verbose_md:
            markdown(self.folder / (name + ".md"), title, safe_data(data))

    def scan_exclude(self):
        records = record_root(self.cfg)
        return records if records != self.root and self.folder.is_relative_to(records) else self.folder

    def check_snapshot(self):
        previous = read(self.folder / "profile.json")
        hashes = {}
        for _ in files(self.root, self.cfg["max_file_bytes"], self.scan_exclude(), hashes):
            pass
        head = git(self.root, "rev-parse", "HEAD") or None
        if hashes != previous.get("file_hashes") or head != previous["git"]["head"]:
            # 仅使本次 API 返回的旧报告失效，不改磁盘上的历史记录。
            self.state["stages"].pop("report", None)
            raise ValueError("目标内容或 Git 提交已变化，请另建运行目录重新扫描，原记录已保留")

    def scan(self):
        cfg = self.cfg
        p, source = profile(self.root, cfg, self.scan_exclude(), compact=True)
        if self.args.baseline and not self.args.dry_run and not self.args.offline:
            commands = dict(cfg["baseline"])
            for k in ("test", "bench", "timeout"):
                if getattr(self.args, k) is not None:
                    commands[k] = getattr(self.args, k)
            if commands["timeout"] <= 0:
                raise ValueError("基线超时须为正数")
            if self.args.profile_cmd:
                from .profiling import profile_command
                sample = profile_command(self.root, self.args.profile_cmd, source, commands["timeout"])
                p["baseline"] = [sample]
                p["entries"] = list(dict.fromkeys([x["file"] for x in sample["hotspots"]] + p["entries"]))
            else:
                p["baseline"] = baseline(self.root, commands)
        p["goal"] = self.args.goal
        self.state.update(project_key=p["project_key"], head=p["git"]["head"])
        index = []
        outline_limit = min(6000, cfg["source_chars"] // 10) if len(source) >= 8 else 0
        snippets = excerpts(source, cfg["source_chars"] - outline_limit, entries=p["entries"], index=index)
        outline = symbol_outline(snippets, source, outline_limit)
        used = sum(len(k) + len(v) for k, v in snippets.items()) + sum(map(len, index))
        used += sum(len(k) + sum(len(row) + 3 for row in rows) for k, rows in outline.items())
        p["excerpt_coverage"] = dict(files=len(snippets), indexed_only=len(index), total=p["files"],
                                      chars=used, budget=cfg["source_chars"])
        self.emit("profile", "项目画像", p)
        self.event("scan_profile", "项目画像已生成", current=1, total=2, files=p["files"], lines=p["lines"])
        save(self.folder / "scan_input.json", snippets=snippets, file_index=index, symbols=outline, max_candidates=self.limit)
        context = analyst_profile(p)
        reply = self.model("analyst", dict(profile=context, snippets=snippets, file_index=index, symbols=outline,
                                           max_candidates=self.limit)) if self.limit else {"candidates": []}
        items = reply.get("candidates", [])
        name = cfg["roles"]["analyst"]
        expected = not self.args.dry_run and name != "none" and (name == "fake" or not self.args.offline)
        if not isinstance(items, list) or (expected and "candidates" not in reply):
            raise ValueError("分析员返回的候选格式错误")
        checked, seen = [], set()
        for i, item in enumerate(items[:self.limit]):
            obj = verify(item if isinstance(item, dict) else {"invalid": item}, source, p.get("baseline", []))
            assign_id(obj, seen, f"invalid-{i+1}")
            checked.append(obj)
        self.emit("candidates", "候选与证据复核", dict(candidates=checked, feature_gaps=[]))
        self.state["head"] = p["git"]["head"]

    def scout(self):
        folder = self.input_dir
        if (self.folder / "profile.json").is_file() and self.args.command == "run":
            folder = self.folder
        p = read(folder / "profile.json")
        data = read(folder / "candidates.json")
        candidates = data["candidates"]
        previous = {}
        old_queries = []
        if self.scope and (folder / "references.json").exists() and data.get("reference_set"):
            saved = read(folder / "references.json")
            if data["reference_set"] == saved.get("reference_set"):
                previous = saved
                old_queries = read(folder / "queries.json")["queries"]
        selected = self.selected(candidates + (data.get("feature_gaps", []) if self.scope else []))
        snippets = read(folder / "scan_input.json")["snippets"]
        sanitizer = Sanitizer(self.root, self.cfg, p["git"]["remotes"])
        search = Search(self.cfg["search"], self.folder, sanitizer, self.model, self.args.offline,
                        self.args.dry_run, self.fake_web, self.search_event,
                        record_root=self.cfg["record_root"], project_key=p["project_key"],
                        web_identity=self.web_identity)
        # 只在同一次侦察、项目输入与实际角色配置不变时复用项目级调研。
        project_key = digest([p, candidates, snippets, self.cfg["search"], self.cfg["private_terms"],
                              self.cfg["public_terms"], self.args.offline, self.args.dry_run, self.limit,
                              self.web_identity if "web" in self.cfg["search"]["providers"] else None,
                              self._backend_identity("scout"), self._backend_identity("compare"),
                              prompt("scout", {}), prompt("compare", {})])

        def project_digest(refs, queries):
            return digest([project_key, refs.get("competitors"), refs.get("comparisons"),
                           [q for q in queries if q["target"] == "project"]])

        reuse = (previous and not self.args.dry_run
                 and isinstance(previous.get("competitors"), list) and isinstance(previous.get("comparisons"), list)
                 and previous.get("project_digest") == project_digest(previous, old_queries)
                 and all(q.get("status") in ("已查询", "模拟", "缓存", "已拦截")
                         for q in old_queries if q["target"] == "project"))
        if reuse:
            self.event("project_reuse", "沿用本轮项目级查询和竞品对比，仅复查指定候选")
        try:
            refs = scout(p, selected, search, self.model, snippets, self.cfg["search"],
                         previous_project=previous if reuse else None,
                         limit=self.limit, only=self.scope, max_feature_gaps=self.cfg["max_feature_gaps"],
                         judge_batch_size=self.cfg["judge_batch_size"], progress=self.progress,
                         judge_enabled=not self.args.dry_run and self.cfg["roles"]["judge"] != "none"
                         and (not self.args.offline or self.cfg["roles"]["judge"] == "fake"))
        finally:
            retained = [q for q in old_queries if q["target"] != self.scope and (reuse or q["target"] != "project")]
            self.emit("queries", "查询净化记录（仅本地）", dict(queries=retained + search.queries))
        # 首次只查单项时的项目提示不代表完整项目，不能升级为可复用的完整对比。
        if not self.scope or reuse:
            refs["project_digest"] = project_digest(refs, retained + search.queries)
        refs["simulated"] = self.state["simulated"]
        merged_ids = set(refs.get("merged_ids") or [])
        refs["scope"] = [item["id"] for item in selected if item["id"] not in merged_ids]
        if previous:
            refs["cards"] += [c for c in previous["cards"] if c["id"] != self.scope]
            refs["scope"] += [cid for cid in previous["scope"] if cid != self.scope]
            refs["feature_gaps"] = data.get("feature_gaps", [])
            refs["merged_ids"] = [cid for cid in previous.get("merged_ids", []) if cid != self.scope]
            refs["simulated"] |= previous.get("simulated", False)
        refs["reference_set"] = digest(refs)
        self.emit("references", "参考与竞品", refs)
        self.emit("candidates", "候选与竞品差距", dict(candidates=candidates, feature_gaps=refs["feature_gaps"],
                                                     reference_set=refs["reference_set"]))

    def report(self):
        folder = self.folder if self.args.command == "run" else self.input_dir
        profile_data = read(folder / "profile.json")
        candidate_data = read(folder / "candidates.json")
        items = candidate_data["candidates"] + candidate_data.get("feature_gaps", [])
        state = self.state if self.args.command == "run" else self.input_state
        ready = state["stages"].get("scout", {}).get("status") == "done"
        refs = read(folder / "references.json") if ready else {}
        if ready and refs.get("reference_set") != candidate_data.get("reference_set"):
            raise ValueError("候选与参考批次不同，请重跑 scout")
        queries = read(folder / "queries.json")["queries"] if ready else []
        if not self.scope and "scope" in refs:
            items = [c for c in items if c["id"] in refs["scope"] or c.get("category") == "feature_gap"]
        if self.scope:
            items = self.selected(items)
        else:
            gap_ids = {g["id"] for g in candidate_data.get("feature_gaps", [])}
            items = [c for c in items if c["id"] not in gap_ids][:self.limit] + [
                c for c in items if c["id"] in gap_ids]
        queries = [q for q in queries if q["target"] in {"project", *(c["id"] for c in items)}]
        save(self.folder / "report_input.json", candidates=[c["id"] for c in items],
             profile=digest(profile_data), references=digest(refs))
        refs.setdefault("simulated", self.state["simulated"])
        data = build_report_data(profile_data, items, refs, queries, run_dir=self.folder)
        (self.folder / "report.md").write_text(data["markdown"], "utf8")
        save(self.folder / "report.json", **data)

    def probe(self):
        provider, query = getattr(self.args, "_probe", (None, None))
        if not provider or not query:
            raise ValueError("试查需要指定后端和查询词")
        search = Search(self.cfg["search"], self.folder, Sanitizer(self.root, self.cfg, extract_remotes(self.root)),
                        self.model, self.args.offline, self.args.dry_run, self.fake_web,
                        self.search_event, record_root=self.cfg["record_root"], web_identity=self.web_identity)
        try:
            hits = search.query(provider, query, "probe")
        finally:
            self.emit("queries", "试查净化记录（仅本地）", dict(queries=search.queries))
        status = search.queries[0]["status"]
        if status not in ("已查询", "模拟", "缓存", "预演"):
            raise RuntimeError("试查未完成，" + status)
        self.probe_data = dict(results=hits, query_status=status)

    def execute(self):
        stages = self.state["stages"]
        labels = {"scan": "扫描项目", "scout": "查找参考", "report": "生成报告"}
        outputs = {"scan": ["profile.json", "candidates.json", "scan_input.json"],
                   "scout": ["queries.json", "references.json"], "report": ["report.md", "report.json"]}
        if self.state.get("tamper_warning"):
            raise RuntimeError("上次只读检查发现变动，已保留现场，未自动回滚。请人工检查后使用新运行目录")
        sequence = ("probe",) if self.args.command == "probe" else STAGES
        labels["probe"] = "试查公开参考"
        self.state["progress"]["stage_total"] = len(sequence)
        # 在写入 running 状态前核对可复用的快照，发现变化时保留原报告和断点。
        old_scan = stages.get("scan", {})
        if (self.args.command == "run" and old_scan.get("status") == "done"
                and old_scan.get("options") == self.stage_options("scan")
                and all((self.folder / name).is_file() for name in outputs["scan"])):
            self.check_snapshot()
        before = self.budget.snapshot()
        self.event("run_start", "开始运行", current=0, total=len(sequence))
        try:
            for index, stage in enumerate(sequence, 1):
                if self.args.command not in ("run", stage):
                    continue
                self.state["current_stage"] = stage
                self.state["progress"]["stage_index"] = index
                old = stages.get(stage, {})
                fingerprint = self.stage_options(stage)
                if (self.args.command == "run" and old.get("status") == "done"
                        and old.get("options") == fingerprint
                        and all((self.folder / name).is_file() for name in outputs[stage])):
                    if self.args.verbose_md:
                        names = {"scan": ["profile", "candidates"], "scout": ["queries", "references"]}
                        titles = {"profile": "项目画像", "candidates": "候选与证据复核",
                                  "queries": "查询净化记录（仅本地）", "references": "参考与竞品"}
                        for name in names.get(stage, []):
                            markdown(self.folder / (name + ".md"), titles[name],
                                     safe_data(read(self.folder / (name + ".json"))))
                    self.log(f"{stage} 复用完成记录")
                    self.event("stage_reuse", "复用已完成阶段", current=1, total=1)
                    continue
                self.retry_stage = old.get("status") in ("running", "failed", "partial") and old.get("options") == fingerprint
                for downstream in sequence[index:]:
                    stages.pop(downstream, None)
                stages[stage] = dict(status="running", options=fingerprint, started=now(), finished=None)
                self.event("stage_start", "开始" + labels[stage], current=0, total=1)
                self.log(f"{stage} 开始")
                try:
                    upstream = self.input_state if self.args.command != "run" else self.state
                    if stage in ("report", "scout") and upstream["stages"].get("scan", {}).get("status") != "done":
                        if upstream.get("preview_of"):
                            raise ValueError(f"preview/ 仅用于预演查询和提示词预览，请对原运行目录 {upstream['preview_of']} 执行 {stage}")
                        raise ValueError("请先完成 scan 画像与候选复核")
                    getattr(self, stage)()
                except (Exception, KeyboardInterrupt) as exc:
                    status = "partial" if isinstance(exc, (KeyboardInterrupt, BudgetExceeded)) else "failed"
                    message = "用户中断，已保留进度" if status == "partial" else "阶段执行失败"
                    if isinstance(exc, BudgetExceeded):
                        message = "预算已用完，未查完，已保留进度"
                        self.event("budget_exceeded", message)
                    if isinstance(exc, AccountIssue):
                        message = str(exc)
                    if self.state.get("tamper_warning"):
                        message = "目标目录发生变动，已保留现场，未自动回滚"
                    stages[stage].update(status=status, finished=now())
                    self.state["model_usage"] = dict(calls=self.budget.calls_used - before["calls_used"],
                                                     input_chars=self.budget.input_chars_used - before["input_chars_used"])
                    self.state.update(status=status, finished=now(), error=dict(type=type(exc).__name__, message=message))
                    self.store()
                    self.log(f"{stage} 中断")
                    self.event("stage_failed", message)
                    self.event("run_" + status, message)
                    raise
                stages[stage].update(status="done", finished=now())
                self.event("stage_done", labels[stage] + "完成", current=1, total=1)
                self.log(f"{stage} 完成")
            self.state["model_usage"] = dict(calls=self.budget.calls_used - before["calls_used"],
                                             input_chars=self.budget.input_chars_used - before["input_chars_used"])
            self.state.update(status="done", finished=now())
            self.event("run_done", "运行完成", current=len(sequence), total=len(sequence))
            return self.folder
        finally:
            self.close()

    def close(self):
        if self._ephemeral is not None:
            self._ephemeral.cleanup()
            self._ephemeral = None

    def result(self):
        if self._ephemeral is not None or not self.folder.exists():
            return dict(ok=self.state["status"] == "done", run_dir=None, status=self.state["status"],
                        stages=self.state["stages"], tamper_warning=self.state.get("tamper_warning"),
                        report_path=None, report=None, **(self.probe_data or {}))
        ready = self.state["stages"].get("report", {}).get("status") == "done"
        report = optional(self.folder / "report.json") if ready else None
        return dict(ok=self.state["status"] == "done", run_dir=str(self.folder), status=self.state["status"],
                    model_usage=self.state.get("model_usage"),
                    stages=self.state["stages"], tamper_warning=self.state.get("tamper_warning"),
                    report_path=str(self.folder / "report.md") if report else None, report=report,
                    **(self.probe_data or {}))


def run_pipeline(options: RunOptions, cfg: dict | None = None) -> dict:
    pipeline = None
    try:
        pipeline = Pipeline(options, cfg if cfg is not None else config(options.config))
        pipeline.execute()
        return pipeline.result()
    except (Exception, KeyboardInterrupt) as exc:
        result = pipeline.result() if pipeline else dict(run_dir=None, stages={}, tamper_warning=None,
                                                       report_path=None, report=None)
        status = "partial" if isinstance(exc, (KeyboardInterrupt, BudgetExceeded)) else "failed"
        error = dict(type=type(exc).__name__, message=redact(exc))
        if pipeline and isinstance(exc, AccountIssue):
            cmd = build_resume_cmd(pipeline.state, command=options.command, target=options.target,
                                   run_dir=result["run_dir"])
            if cmd:
                error["resume_cmd"] = cmd
        return dict(result, ok=False, status=status, error=error)
