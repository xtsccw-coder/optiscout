"""只读生成任务书。批准由本地显式操作写入独立账本。"""
import hashlib
import re
from pathlib import Path, PureWindowsPath

from .common import ID_RE, check_path, config, digest, read, save, write_lock
from .pipeline import Pipeline, RunOptions, now
from .privacy import redact, safe_data
from .records import extract_resume_options, optional
from .report import reference_view, text, value
from .scan import git

MODIFIED = "计划内容已修改，原批准已失效，请重新审批"
DRIFT = "目标项目基线已漂移，原批准已失效，请重新审批"
TEXT = ("title", "goal", "background", "rationale", "problem", "expected_gain", "cost")
LISTS = ("files", "allowed_scope", "rejected_alternatives", "steps", "prohibitions",
         "verify_commands", "manual_acceptance", "stop_conditions")


def _id(value):
    if not isinstance(value, str) or not ID_RE.fullmatch(value):
        raise ValueError("编号无效")
    return value


def _folder(run_dir):
    if not run_dir or not str(run_dir).strip():
        raise ValueError("运行目录不能为空")
    folder = check_path(Path(run_dir).resolve())
    for path in (folder / "plans", folder / "plan_approvals.json", folder / "state.json"):
        if path.is_symlink() or path.is_junction():
            raise ValueError("计划记录不能使用链接")
    return folder


def _state(folder):
    state = read(folder / "state.json")
    if state.get("tamper_warning"):
        raise ValueError("运行存在只读变动警报 tamper_warning，请检查现场后重新运行")
    if state.get("status") != "done" or state.get("incomplete"):
        raise ValueError("运行尚未完成，不能生成或批准计划")
    return state


def _source(folder, state, only, from_patrol):
    if only and from_patrol:
        raise ValueError("--only 和 --from-patrol 只能选择一个")
    change = None
    if from_patrol:
        _id(from_patrol)
        if state.get("kind") != "patrol" or state.get("stages", {}).get("patrol", {}).get("status") != "done":
            raise ValueError("请指定已完成的巡逻运行目录")
        doc = read(folder / "patrol.json")
        change = next((r for r in doc["changes"] if r["id"] == from_patrol), None)
        if not change or doc.get("incomplete") or change.get("dismissed") or change.get("decision") == "ignore":
            raise ValueError("巡逻变化不存在、已被驳回或尚未查完")
        if (change.get("status") != "verified" or change.get("decision") not in ("act", "watch")
                or (change.get("ref_uid") != "local" and not change.get("ref"))):
            raise ValueError("巡逻来源未核实")
        candidate, card = change.get("candidate") or {}, change.get("card") or {}
        if candidate.get("id") != change.get("candidate_id") or candidate.get("stable_key") != change.get("candidate_key"):
            raise ValueError("巡逻候选与证据未核实")
        refs = list(card.get("refs", []))
        if change.get("ref"):
            ref = change["ref"]
            refs = [r for r in refs if r.get("url") != ref.get("url")] + [ref]
    else:
        if state.get("kind") == "patrol":
            raise ValueError("请用 --from-patrol 指定巡逻变化编号")
        data, references = read(folder / "candidates.json"), read(folder / "references.json")
        if (state["stages"].get("scout", {}).get("status") != "done"
                or data.get("reference_set") != references.get("reference_set")):
            raise ValueError("请先完成同一批候选与参考的核实")
        if not only:
            eligible = {c["id"] for c in references["cards"] if c.get("status") == "verified"
                        and c.get("verdict") != "no_action"}
            ranked = sorted(data["candidates"] + data.get("feature_gaps", []), key=value, reverse=True)
            only = next((c["id"] for c in ranked if c["id"] in eligible and c.get("status") == "verified"
                         and c.get("lifecycle_status", "open") == "open"), None)
            if not only:
                raise ValueError("找不到已核实且可行动的候选，请先核实参考卡片")
        _id(only)
        candidate = next((c for c in data["candidates"] + data.get("feature_gaps", []) if c["id"] == only), {})
        card = next((c for c in references["cards"] if c["id"] == only), {})
        refs = card.get("refs", [])
    if (candidate.get("status") != "verified" or card.get("status") != "verified"
            or candidate.get("lifecycle_status", "open") != "open" or candidate.get("secret_type")
            or card.get("id") != candidate.get("id")):
        raise ValueError("候选不存在、已关闭或候选与参考卡片未核实")
    license_id = (optional(folder / "profile.json") or {}).get("license")
    if not isinstance(refs, list) or any(not isinstance(r, dict) for r in refs):
        raise ValueError("参考链接未核实")
    refs = [reference_view(r, license_id) for r in refs]
    if any(not r["link_safe"] for r in refs):
        raise ValueError("参考链接未核实")
    return candidate, card, change, refs


def _path(root, name):
    win = PureWindowsPath(name)
    if (not win.parts or win.anchor or ".." in win.parts or win.is_reserved()
            or any(part.endswith((" ", ".")) or part.lower() == ".git" for part in win.parts)
            or re.search(r'[:*?"<>|\x00-\x1f]', name)):
        raise ValueError("计划路径必须是项目内合法相对路径")
    path = root
    for part in win.parts:
        path = check_path(path / part)
        if path.is_symlink() or path.is_junction():
            raise ValueError("计划路径不能经过链接")
    if not path.resolve().is_relative_to(root):
        raise ValueError("计划路径越界")
    return path


def _validate(obj, root):
    for key in TEXT:
        if not isinstance(obj.get(key), str) or not obj[key].strip():
            raise ValueError(f"计划缺少 {key}")
    for key in LISTS:
        values = obj.get(key)
        if not isinstance(values, list) or not all(isinstance(v, str) and v.strip() for v in values):
            raise ValueError(f"计划 {key} 应为字符串列表")
        if not values and key not in ("verify_commands", "manual_acceptance"):
            raise ValueError(f"计划缺少 {key}")
    if not obj["verify_commands"] and not any(len(v.strip()) >= 5 and v.strip() not in ("待确认", "待人工确认", "需要人工验收")
                                              for v in obj["manual_acceptance"]):
        raise ValueError("无自动验证命令时必须写明人工验收方法")
    scope = [_path(root, name) for name in obj["allowed_scope"]]
    for name in obj["files"]:
        path = _path(root, name)
        if path.is_dir() or not any(path.is_relative_to(p) for p in scope):
            raise ValueError("计划文件超出允许范围或指向目录")


def _baseline(root, obj):
    if not root.is_dir():
        raise ValueError(DRIFT)
    hashes = {}
    for name in obj["files"]:
        path = _path(root, name)
        if path.is_file():
            with path.open("rb") as stream:
                hashes[name] = hashlib.file_digest(stream, "sha256").hexdigest()
        else:
            hashes[name] = None
    return dict(baseline_head=git(root, "rev-parse", "HEAD") or None,
                baseline_files_digest=digest([str(root), hashes]))


def _digest(doc, md):
    core = {k: v for k, v in doc.items() if k not in
            ("status", "approval", "stale_reason", "content_digest", "effective_status")}
    return digest([core, hashlib.sha256(md.read_bytes()).hexdigest()])


def _markdown(doc):
    lines = ["# " + text(doc["title"]), "", "审批状态以同目录 JSON 和运行目录审批账本的实时校验为准。"]

    def section(name, values):
        lines.extend(["", "## " + name, ""])
        lines.extend("- " + text(v) for v in values)

    section("1. 目标与背景", [doc["goal"], doc["background"], "来源 " + doc["candidate_id"],
                          "证据位置 " + "、".join(doc["locations"]), "证据 " + str(doc["evidence"])])
    section("2. 问题、预期收益和代价", [doc[k] for k in ("problem", "expected_gain", "cost")])
    section("3. 涉及文件", doc["files"])
    section("4. 允许修改范围", doc["allowed_scope"])
    section("5. 参考与许可", [doc["license_conclusion"]])
    for ref in doc["refs"]:
        lines.append(f"- {text(ref['name'])} <{ref['url']}> · {text(ref.get('pinned_sha') or ref.get('version') or '无固定版本')} · {text(ref.get('license'))}")
    section("6. 选择理由与放弃的方案", [doc["rationale"], *doc["rejected_alternatives"]])
    section("7. 实施步骤", [f"{i}. {s}" for i, s in enumerate(doc["steps"], 1)])
    section("8. 禁止事项", doc["prohibitions"])
    section("9. 验证与人工验收", [*("命令 " + s for s in doc["verify_commands"]),
                                   *("人工 " + s for s in doc["manual_acceptance"])])
    section("10. STOP 条件与项目基线", [*doc["stop_conditions"], "HEAD " + (doc["baseline_head"] or "无"),
                                           "文件摘要 " + doc["baseline_files_digest"]])
    return "\n".join(lines) + "\n"


def plan(run_dir, *, only=None, from_patrol=None, cfg=None, offline=False, dry_run=False, on_event=None):
    folder = _folder(run_dir)
    state = _state(folder)
    saved = extract_resume_options(state, folder=folder)
    cfg = cfg if cfg is not None else config(saved["config"])
    candidate, card, change, refs = _source(folder, state, only, from_patrol)
    dry_run = dry_run or saved["dry_run"]
    opts = RunOptions(command="plan", target=str(folder), on_event=on_event, dry_run=dry_run,
                      offline=offline or saved["offline"] or bool(state.get("simulated")))
    pipeline = Pipeline(opts, cfg)
    pipeline.state["current_stage"] = "plan"
    try:
        result = pipeline.model("planner", safe_data(dict(candidate=candidate, card=card, change=change, refs=refs)))
    except (Exception, KeyboardInterrupt):
        if pipeline.state.get("tamper_warning"):
            pipeline.state.update(status="failed", finished=now())
            pipeline.store()
        raise
    if dry_run:
        return dict(dry_run=True, run_dir=str(folder), message="已写入提示词，未生成可审批计划")
    if not result:
        raise ValueError("方案员未启用或没有返回计划，请检查离线配置")
    doc = safe_data({k: result.get(k) for k in (*TEXT, *LISTS)})
    if isinstance(doc["manual_acceptance"], str):
        doc["manual_acceptance"] = [doc["manual_acceptance"]] if doc["manual_acceptance"].strip() else []
    _validate(doc, pipeline.root)
    conclusions = list(dict.fromkeys(r["license_risk"] for r in refs))
    if any(r["license_level"] == "danger" for r in refs):
        rule = "GPL/AGPL 只借思路，禁止照抄"
        conclusions.append(rule)
        doc["prohibitions"].append(rule)
    with write_lock(folder):
        latest = _state(folder)
        if _source(folder, latest, only, from_patrol) != (candidate, card, change, refs):
            raise ValueError("方案生成期间来源发生变化，请重新核实")
        directory = folder / "plans"
        directory.mkdir(exist_ok=True)
        seq = max((int(m[1]) for p in directory.iterdir() if (m := re.match(r"^(\d+)-", p.name))), default=0) + 1
        pid = _id(f"{seq:03}-{_id(from_patrol or candidate['id'])[:55]}")
        md = directory / (pid + ".md")
        doc.update(id=pid, schema_version=1, status="pending", source_kind="patrol" if change else "candidate",
                   candidate_id=candidate["id"], patrol_change_id=from_patrol, refs=refs,
                   locations=safe_data(candidate.get("locations", [])), evidence=safe_data(candidate.get("evidence")),
                   license_conclusion="。".join(dict.fromkeys(conclusions)) or "自行实现，无外部参考可复制",
                   created=now(), approval=None, stale_reason=None, md_file="plans/" + md.name,
                   **_baseline(pipeline.root, doc))
        with md.open("xb") as stream:
            stream.write(_markdown(doc).encode("utf8"))
        doc["content_digest"] = _digest(doc, md)
        save(md.with_suffix(".json"), **doc)
    return doc


def _load(folder, pid):
    path = folder / "plans" / (_id(pid) + ".json")
    md = path.with_suffix(".md")
    if path.is_symlink() or md.is_symlink() or not path.is_file():
        raise ValueError("计划不存在或使用了链接")
    doc = read(path)
    if doc.get("id") != pid or doc.get("md_file") != "plans/" + md.name:
        raise ValueError(MODIFIED)
    return doc, path, md


def _ledger(folder):
    path = folder / "plan_approvals.json"
    return read(path)["approvals"] if path.exists() else {}


def _decide(run_dir, plan_id, decision, reason=""):
    folder = _folder(run_dir)
    if not folder.is_dir():
        raise ValueError("运行目录不存在")
    with write_lock(folder):
        doc, path, md = _load(folder, plan_id)
        ledger = _ledger(folder)
        if decision == "approved":
            state = _state(folder)
            root = check_path(Path(state["target"]).resolve())
            _validate(doc, root)
            _, _, _, refs = _source(folder, state, None if doc["patrol_change_id"] else doc["candidate_id"],
                                     doc["patrol_change_id"])
            if doc["refs"] != refs:
                raise ValueError("参考已变化，请重新生成计划")
            if any(r["license_level"] == "danger" for r in refs) and not all(
                    "只借思路，禁止照抄" in value for value in (doc["license_conclusion"], " ".join(doc["prohibitions"]))):
                raise ValueError("缺少 GPL/AGPL 禁止照抄红线")
            doc.update(_baseline(root, doc))
            if not md.is_file():
                raise ValueError("计划任务书已缺失，无法批准")
            doc["content_digest"] = _digest(doc, md)
        else:
            doc["content_digest"] = _digest(doc, md) if md.is_file() else None
        approval = dict(plan_id=plan_id, decision=decision, decided_at=now(), reason=redact(reason),
                        **{k: doc[k] for k in ("content_digest", "baseline_head", "baseline_files_digest")})
        ledger[plan_id] = approval
        doc.update(status=decision, approval=approval, stale_reason=None)
        # 两次原子替换之间如被中断，账本与卡片不一致时一律拒绝执行。
        save(folder / "plan_approvals.json", approvals=ledger)
        save(path, **doc)
    return doc


def approve_plan(run_dir, plan_id):
    return _decide(run_dir, plan_id, "approved")


def reject_plan(run_dir, plan_id, reason=""):
    return _decide(run_dir, plan_id, "rejected", reason)


def _effective(folder, doc, md):
    approval = _ledger(folder).get(doc["id"])
    if not approval and doc.get("status") == "pending" and doc.get("approval") is None:
        status = "pending"
    elif (not isinstance(approval, dict) or approval != doc.get("approval")
          or approval.get("plan_id") != doc["id"] or approval.get("decision") != doc.get("status")
          or approval.get("decision") not in ("approved", "rejected")):
        return "stale", "审批账本与计划不一致，请重新审批"
    elif approval["decision"] == "rejected":
        return "rejected", approval.get("reason") or "计划已驳回"
    else:
        status = "approved"
    if (not md.is_file() or _digest(doc, md) != doc["content_digest"]
            or (approval and approval.get("content_digest") != doc["content_digest"])):
        return "stale", MODIFIED
    state = _state(folder)
    root = check_path(Path(state["target"]).resolve())
    if doc.get("patrol_change_id"):
        _source(folder, state, None, doc["patrol_change_id"])
    _validate(doc, root)
    if any(value != (approval or doc).get(k) for k, value in _baseline(root, doc).items()):
        return "stale", DRIFT
    return status, None


def verify_plan_approval(run_dir, plan_id):
    try:
        folder = _folder(run_dir)
        doc, _, md = _load(folder, plan_id)
        status, reason = _effective(folder, doc, md)
        if status == "approved":
            return True, ""
        return False, reason or "计划尚未批准"
    except (KeyError, OSError, ValueError, TypeError, AttributeError) as exc:
        return False, redact(exc)


def list_plans(run_dir):
    try:
        folder = _folder(run_dir)
    except ValueError:
        return []
    plans = []
    for path in sorted((folder / "plans").glob("*.json")):
        try:
            doc, _, md = _load(folder, path.stem)
            status, reason = _effective(folder, doc, md)
        except (OSError, KeyError, ValueError, TypeError, AttributeError) as exc:
            doc = {"id": path.stem}
            status, reason = "stale", redact(exc)
        plans.append(dict(doc, effective_status=status, stale_reason=reason))
    return plans
