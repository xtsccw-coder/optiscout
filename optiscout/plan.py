"""只读生成任务书。批准由本地显式操作写入独立账本。"""
import hashlib
import re
from pathlib import Path, PurePosixPath, PureWindowsPath

from .common import ID_RE, check_path, config, digest, number, read, save, write_lock
from .pipeline import Pipeline, RunOptions, now
from .privacy import redact, safe_data
from .records import extract_resume_options, optional
from .report import reference_view, text, value
from .scan import git
from .winutil import fs_path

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
    if len(str(root / name).encode("utf-16-le")) >= 2 * 240:
        root = fs_path(root)
    path = root
    for part in win.parts:
        path = check_path(path / part)
        if path.is_symlink() or path.is_junction():
            raise ValueError("计划路径不能经过链接")
    if not path.resolve().is_relative_to(root):
        raise ValueError("计划路径越界")
    return path


def _check_note(note, label):
    if (not isinstance(note, str) or not note.strip() or re.search(r"[\x00-\x1f\x7f]", note)
            or redact(note) != note or "[疑似密钥:" in note):
        raise ValueError(f"{label} 须为不含密钥或控制符的非空单行中文说明")


def _validate_command_notes(obj):
    if "command_notes" not in obj or obj["command_notes"] is None:
        return
    notes = obj["command_notes"]
    if not isinstance(notes, dict):
        raise ValueError("command_notes 必须是对象")
    unknown = set(notes) - {"verify_commands", "metric", "guards"}
    if unknown:
        raise ValueError(f"command_notes 包含不支持的字段：{', '.join(sorted(unknown))}")
    if "verify_commands" in notes and notes["verify_commands"] is not None:
        vnotes = notes["verify_commands"]
        if not isinstance(vnotes, list) or len(vnotes) != len(obj["verify_commands"]):
            raise ValueError("command_notes.verify_commands 必须与 verify_commands 一一对应")
        for note in vnotes:
            _check_note(note, "command_notes.verify_commands")
    if "metric" in obj:
        guards = obj["metric"].get("guards", [])
        if "metric" in notes and notes["metric"] is not None:
            _check_note(notes["metric"], "command_notes.metric")
        if "guards" in notes and notes["guards"] is not None:
            gnotes = notes["guards"]
            if not isinstance(gnotes, list) or len(gnotes) != len(guards):
                raise ValueError("command_notes.guards 必须与 metric.guards 一一对应")
            for note in gnotes:
                _check_note(note, "command_notes.guards")
    else:
        if notes.get("metric") not in (None, ""):
            raise ValueError("计划无 metric 时，command_notes.metric 必须为空")
        if notes.get("guards") not in (None, []):
            raise ValueError("计划无 metric 时，command_notes.guards 必须为空")


def plan_command_items(doc):
    notes = doc.get("command_notes") if isinstance(doc.get("command_notes"), dict) else {}
    if "metric" in doc:
        metric = doc["metric"]
        _validate_metric(metric)
        m_note = notes.get("metric") if isinstance(notes.get("metric"), str) else ""
        yield "指标", metric["command"], m_note.strip()
        g_notes = notes.get("guards") if isinstance(notes.get("guards"), list) else []
        for idx, cmd in enumerate(metric.get("guards", [])):
            g_note = g_notes[idx] if idx < len(g_notes) and isinstance(g_notes[idx], str) else ""
            yield "Guard", cmd, g_note.strip()
    if not isinstance(doc.get("verify_commands"), list):
        raise ValueError("计划 verify_commands 应为命令数组")
    v_notes = notes.get("verify_commands") if isinstance(notes.get("verify_commands"), list) else []
    for idx, cmd in enumerate(doc["verify_commands"]):
        v_note = v_notes[idx] if idx < len(v_notes) and isinstance(v_notes[idx], str) else ""
        yield "验证", cmd, v_note.strip()


def plan_commands(doc):
    for kind, cmd, _ in plan_command_items(doc):
        yield kind, cmd


def _validate_metric(m):
    if not isinstance(m, dict) or m.get("direction") not in ("min", "max"):
        raise ValueError("metric.direction 必须是 min 或 max")
    number(m.get("min_delta", 0), "metric.min_delta", zero=True)
    if not isinstance(m.get("guards", []), list):
        raise ValueError("metric.guards 必须是命令数组")
    if not isinstance(m.get("command"), str) or ("regex" in m) == ("json_path" in m):
        raise ValueError("指标需要 command，并从 regex 和 json_path 中选一个")
    pattern = m.get("regex", m.get("json_path"))
    if not isinstance(pattern, str) or not pattern.strip():
        raise ValueError("指标提取规则不能为空")
    if "regex" in m:
        try:
            re.compile(pattern)
        except re.error as exc:
            raise ValueError("指标正则无效") from exc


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
    scope = []
    for name in obj["allowed_scope"]:
        _path(root, name)
        scope.append(PurePosixPath(name.replace("\\", "/")))
    for kind, cmd in plan_commands(obj):
        if (not isinstance(cmd, str) or not cmd.strip() or re.search(r"[\x00-\x1f\x7f]", cmd)
                or redact(cmd) != cmd or "[疑似密钥:" in cmd):
            raise ValueError(f"{kind}命令须为不含密钥或控制符的单行文本")
        if re.search(r"(?i)\bgit(?:\.exe)?\b[^\n]*?\b(?:push|merge|pull|send-pack)\b", cmd):
            raise ValueError("检查命令不得合并或推送代码")
        if re.search(r"(?i)\boptiscout\b.*?\b(?:approve|reject|improve|adopt|discard)\b", cmd):
            raise ValueError("检查命令不得审批计划或操作改进工作树")
    _validate_command_notes(obj)
    deletes = obj.get("allow_delete", [])
    if not isinstance(deletes, list) or not all(isinstance(p, str) and p in obj["files"] for p in deletes):
        raise ValueError("allow_delete 只能逐个列出 files 中允许删除的路径")
    for name in obj["files"]:
        path = _path(root, name)
        if path.is_dir() or not any(PurePosixPath(name.replace("\\", "/")).is_relative_to(p) for p in scope):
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
    def cmd_block(label, cmd, note=""):
        head = f"- {label}　{text(note)}" if note else f"- {label}"
        lines.extend([head, "", "      " + cmd, ""])

    notes = doc.get("command_notes") if isinstance(doc.get("command_notes"), dict) else {}
    if doc.get("allow_delete"):
        section("明确允许删除", doc["allow_delete"])
    if m := doc.get("metric"):
        lines.extend(["", "## 实验指标", ""])
        m_note = notes.get("metric").strip() if isinstance(notes.get("metric"), str) else ""
        cmd_block("指标命令", m["command"], m_note)
        lines.append("- 提取规则　" + text(str(m.get("regex", m.get("json_path")))))
        lines.append(f"- 方向 {m['direction']}，最小改善 {m.get('min_delta', 0)}")
        g_notes = notes.get("guards") if isinstance(notes.get("guards"), list) else []
        for idx, g in enumerate(m.get("guards", [])):
            g_note = g_notes[idx].strip() if idx < len(g_notes) and isinstance(g_notes[idx], str) else ""
            cmd_block("Guard", g, g_note)
    lines.extend(["", "## 9. 验证与人工验收", ""])
    v_notes = notes.get("verify_commands") if isinstance(notes.get("verify_commands"), list) else []
    for idx, cmd in enumerate(doc["verify_commands"]):
        v_note = v_notes[idx].strip() if idx < len(v_notes) and isinstance(v_notes[idx], str) else ""
        cmd_block("验证命令", cmd, v_note)
    lines.extend("- 人工 " + text(s) for s in doc["manual_acceptance"])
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
    for key in ("metric", "allow_delete", "command_notes"):
        if result.get(key) is not None:
            doc[key] = safe_data(result[key])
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
    # Windows 的 is_file() 不区分大小写。真正缺失的任务书仍允许驳回。
    names = {entry.name for entry in path.parent.iterdir()}
    if path.name not in names or (md.name not in names and any(n.casefold() == md.name.casefold() for n in names)):
        raise ValueError("计划不存在，请核对计划编号和文件名大小写")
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
