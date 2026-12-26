"""先比较项目和公开元数据，再按变化批量评审。只在完整成功后替换项目基线。"""
import re
from dataclasses import replace
from datetime import datetime, timedelta
from functools import cache
from pathlib import Path
from urllib.parse import urlsplit

from .budget import BudgetController, BudgetExceeded
from .common import ID_RE, check_path, config, digest, read, resolve_role, save, write_lock
from .dependencies import dependency_delta, description, is_manifest, limited_rows, normalize_python_name
from .pipeline import Pipeline, RunOptions, new_run, now
from .privacy import Sanitizer, redact, safe_data, valid_url
from .records import extract_resume_options, list_runs, optional, patrol_state_name, record_root, report_is_ready
from .report import reference_view, text
from .scan import LANG, assign_id, excerpts, extract_remotes, profile, project_key as scan_project_key, verify
from .scout import QUESTIONS, has_assessment, is_secret, license_note, project_hints, strings
from .search import Search, _repo_name

TRACK_FIELDS = ("repo_id", "full_name", "package_name", "version", "pinned_sha", "archived",
                "license", "last_update", "readme_hash", "etag", "readme_etag")


def _project_dir(cfg, key):
    if not isinstance(key, str) or not ID_RE.fullmatch(key):
        raise ValueError("项目键无效")
    root = record_root(cfg)
    path = check_path((root / "_projects" / key).resolve())
    if not path.is_relative_to(root):
        raise ValueError("项目记录目录越界")
    return path


def _elapsed(value, days, *, strict=False):
    try:
        ts = datetime.fromisoformat(value)
        age = datetime.now(ts.tzinfo) - ts
        return age > timedelta(days=days) if strict else age >= timedelta(days=days)
    except (TypeError, ValueError):
        return False


def _provider(ref):
    host = urlsplit(ref["url"]).hostname
    if ref.get("kind") == "stdlib":
        return "stdlib"
    if host == "github.com":
        name = urlsplit(ref["url"]).path.strip("/")
        if ref.get("kind") == "article":
            return None
        try:
            _repo_name(name)
        except ValueError:
            return None
        if name.split("/")[0].lower() in {"topics", "orgs", "users", "collections", "settings", "features",
                                          "marketplace", "sponsors", "explore", "search", "login", "about"}:
            return None
        return "github"
    return {"pypi.org": "pypi", "www.npmjs.com": "npm",
            "npmjs.com": "npm", "registry.npmjs.org": "npm"}.get(host)


def _uid(ref):
    provider = _provider(ref)
    if provider == "github" and ref.get("repo_id"):
        return "github:" + str(ref["repo_id"])
    if provider in ("npm", "pypi") and (name := ref.get("package_name") or ref.get("name")):
        return provider + ":" + (normalize_python_name(name) if provider == "pypi" else name.casefold())
    return ref["url"].rstrip("/").casefold()


def _safe_ref(ref):
    return ref.get("status") == "verified" and ref.get("link_safe") is not False and valid_url(ref.get("url"))


def _register(state, ref, key):
    if not _safe_ref(ref):
        return
    uid = _uid(ref)
    state["known_urls"].update([uid, ref["url"].rstrip("/").casefold()])
    provider = _provider(ref)
    if not provider:
        return
    row = dict.fromkeys(TRACK_FIELDS)
    row.update(ref, provider=provider, link_safe=True, candidate_keys=[])
    if provider == "github":
        row["full_name"] = urlsplit(row["url"]).path.strip("/")
    if provider in ("npm", "pypi") and not row["package_name"]:
        row["package_name"] = row.get("name")
    tracked = state["tracked_refs"].setdefault(uid, row)
    if key and key not in tracked["candidate_keys"]:
        tracked["candidate_keys"].append(key)


def _complete(folder, key):
    folder = check_path(folder.resolve())
    state = optional(folder / "state.json") or {}
    if (state.get("status") != "done" or state.get("project_key") != key or state.get("dry")
            or state.get("tamper_warning") or state.get("incomplete") or state.get("preview_of")):
        return False
    if state.get("kind") == "patrol":
        doc = optional(folder / "patrol.json")
        return bool(doc and doc.get("incomplete") is False and
                    state["stages"].get("patrol", {}).get("status") == "done")
    if any(q["status"].startswith(("中断", "HTTP ", "检索失败"))
           for q in (optional(folder / "queries.json") or {}).get("queries", [])):
        return False
    return (report_is_ready(state) and all(state["stages"].get(k, {}).get("status") == "done"
            for k in ("scan", "scout")) and all(optional(folder / (k + ".json")) for k in
            ("profile", "references", "candidates", "queries", "report")))


def _seed(folder, prior):
    p = read(folder / "profile.json")
    refs, data = read(folder / "references.json"), read(folder / "candidates.json")
    queries = read(folder / "queries.json")["queries"]
    if any(q["status"].startswith(("中断", "HTTP ", "检索失败")) for q in queries):
        raise ValueError("基线检索未完成，不能推进巡逻基线")
    cards = {c["id"]: c for c in refs["cards"]}
    state = dict(project_key=p["project_key"], project_name=p["name"], target=read(folder / "state.json")["target"],
                 baseline_run=str(folder), candidates={}, tracked_refs={}, known_urls=set(),
                 dismissed=prior.get("dismissed", {}), reported_fingerprints=prior.get("reported_fingerprints", {}),
                 pending_alerts=prior.get("pending_alerts", []),
                 queries=[{k: q[k] for k in ("target", "provider", "query")}
                          for q in queries if q.get("query")])
    for c in data["candidates"] + data.get("feature_gaps", []):
        if is_secret(c) or c["status"] != "verified":
            continue
        key = c["stable_key"]
        card = cards.get(c["id"], {})
        state["candidates"][key] = dict(c, lifecycle_status="open", card=card)
        for ref in card.get("refs", []):
            _register(state, ref, key)
    for peer in refs.get("competitors", []):
        _register(state, peer, None)
    for path in (folder / "search_cache").glob("*.json"):
        for hit in (optional(path) or {}).get("results", []):
            if valid_url(hit.get("url")):
                state["known_urls"].update([_uid(hit), hit["url"].rstrip("/").casefold()])
    return state, p


def _runtime(source, ref):
    host = urlsplit(ref["url"]).hostname
    names = {"docs.python.org": ("pyproject.toml", ".python-version"),
             "nodejs.org": ("package.json", ".nvmrc"), "go.dev": ("go.mod",),
             "pkg.go.dev": ("go.mod",), "doc.rust-lang.org": ("Cargo.toml",)}
    for name in names.get(host, ()):
        pattern = r"""(?im)(?:requires-python|rust-version|["']node["']|^go\s)[^\d\n]*(\d+(?:\.\d+){0,2})"""
        if name.startswith("."):
            pattern = r"v?(\d+(?:\.\d+){0,2})"
        match = re.search(pattern, source.get(name, ""))
        if match:
            return match[1]
    return None


def _fetch(search, row, source):
    provider = row.get("provider") or _provider(row)
    etag = row.get("etag")
    if provider == "github":
        return search.track_github(row.get("repo_id"), row.get("full_name"), etag=etag)
    if provider == "stdlib":
        return search.track_stdlib(row, runtime_version=_runtime(source, row))
    if provider in ("pypi", "npm"):
        method = search.track_pypi if provider == "pypi" else search.track_npm
        return method(row["package_name"], etag=etag)
    return {}


def _diff(state, p):
    old, new = state["baseline_file_hashes"], p["file_hashes"]
    added, deleted = sorted(new.keys() - old.keys()), sorted(old.keys() - new.keys())
    modified = sorted(k for k in new.keys() & old.keys() if old[k] != new[k])
    deps = state["baseline_dependencies_digest"] != digest(p["dependencies"])
    return dict(head_changed=state["baseline_head"] != p["git"]["head"], added=added, modified=modified,
                deleted=deleted, deps_changed=deps or any(map(is_manifest, added + modified + deleted)))


def _open(candidate):
    return candidate.get("lifecycle_status", "open") == "open" and candidate.get("status") == "verified"


def _change(key, uid, kind, value, ref=None, **extra):
    return dict(candidate_key=key, ref_uid=uid, change_type=kind, key_new_value=value,
                fingerprint=digest([key, uid, kind, value]), ref=ref, **extra)


def _affected(candidates, packages, manifests, source, python_names):
    """优先用包名、引用及所在子目录缩小范围，无法定位时保守复核。"""
    # 大规模更新时直接保守复核，避免对每个候选反复搜索数千个包名。
    if len(packages) > 128 or any(len(name) > 256 for name in packages):
        return {key for key, c in candidates.items() if _open(c)}
    python_uids = {"pypi:" + name for name in python_names}
    match = re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, sorted(packages))) + r")(?!\w)") if packages else None

    def mentions(text):
        return bool(match.search(text.casefold().replace("-", "_")))

    @cache
    def file_mentions(path):
        # 同一文件可能关联多条建议。只在这次巡逻内复用判断结果，不保留解压后的源码。
        return mentions(source.get(path, ""))

    direct, nearby = set(), set()
    for key, c in candidates.items():
        if not _open(c):
            continue
        refs = c.get("card", {}).get("refs", [])
        # 混合项目也只在 Python 依赖和 PyPI 参考之间按规范名查询。
        if python_uids and any(_safe_ref(ref) and _uid(ref) in python_uids for ref in refs):
            direct.add(key)
            continue
        paths = {loc.rpartition(":")[0] for loc in c["locations"]}
        if paths.intersection(manifests):
            direct.add(key)
            continue
        if any(Path(m).parent != Path(".") and Path(path).is_relative_to(Path(m).parent)
               for m in manifests for path in paths):
            nearby.add(key)
        if not match:
            continue
        text = " ".join([c["title"], *c.get("search_hints", []),
                         *(str(ref.get("package_name") or ref.get("name")) for ref in refs)])
        if mentions(text) or any(map(file_mentions, paths)):
            direct.add(key)
    if direct or nearby:
        return direct or nearby
    if packages and all(Path(m).parent == Path(".") for m in manifests):
        return set()
    return {key for key, c in candidates.items() if _open(c)}


def _incremental(pipe, state, p, source, delta):
    candidates = state["candidates"]
    changed = set(delta["added"] + delta["modified"] + delta["deleted"])
    changes = []
    if not changed:
        return changes
    for c in candidates.values():
        paths = {loc.rpartition(":")[0] for loc in c["locations"]}
        if not paths.intersection(changed):
            continue
        evidence = c.get("evidence")
        items = evidence if isinstance(evidence, list) else [evidence]
        if not any(path in source for path in paths) or all(
                isinstance(s, str) and not any(" ".join(s.split()) in " ".join(source.get(path, "").split())
                                               for path in paths) for s in items):
            c["lifecycle_status"] = "fixed"
        elif not all(path in source for path in paths):
            c["lifecycle_status"] = "stale"
    code = source.subset(k for k in sorted(changed) if k in source and not is_manifest(k)
                         and Path(k).suffix[1:].lower() in LANG and Path(k).suffix.lower() not in
                         (".md", ".json", ".yaml", ".yml", ".toml"))
    if code:
        snippets = excerpts(code, pipe.cfg["source_chars"])
        save(pipe.folder / "scan_input.json", snippets=snippets)
        answer = pipe.model("analyst", dict(profile={k: p[k] for k in ("languages", "license")},
                                             snippets=snippets, max_candidates=pipe.limit))
        analyst = pipe.cfg["roles"]["analyst"]
        enabled = not pipe.args.dry_run and analyst != "none" and (analyst == "fake" or not pipe.args.offline)
        if not isinstance(answer.get("candidates", []), list) or (enabled and "candidates" not in answer):
            raise ValueError("增量扫描候选格式错误")
        seen = {c["id"] for c in candidates.values()}
        for item in answer.get("candidates", [])[:pipe.limit]:
            if not isinstance(item, dict):
                continue
            obj = verify(item, code)
            if obj["status"] != "verified" or is_secret(obj):
                continue
            key = obj["stable_key"]
            old = candidates.get(key)
            if old:
                obj.update(id=old["id"], card=old.get("card", {}))
            else:
                if obj["id"] in seen:
                    obj["id"] = "C-" + key[:12]
                assign_id(obj, seen, "inc-" + key[:12])
            candidates[key] = obj
            if not old or old.get("evidence_hash") != obj["evidence_hash"]:
                changes.append(_change(key, "local", "evidence_changed" if old else "new_candidate",
                                       obj["evidence_hash"]))
    if delta["deps_changed"]:
        manifests = {k: p["file_hashes"].get(k) for k in changed if is_manifest(k)}
        python_names = set()
        details, packages = dependency_delta(state, p, manifests, python_names=python_names)
        delta["dependency_delta"] = details
        value = digest([p["dependencies"], manifests])
        manifest_hash = digest(manifests)
        paths = sorted(manifests)
        for key in sorted(_affected(candidates, packages, manifests, source, python_names)):
            changes.append(_change(key, "local", "dependency_changed", value,
                                   manifests=paths, manifest_hash=manifest_hash, dependency_delta=details))
    return changes


def _track(search, state, source, initial, target_license=None):
    changes, refreshed, signals = [], {}, []
    for uid, old in list(state["tracked_refs"].items()):
        if old.get("provider") == "github" and _provider(old) != "github":
            del state["tracked_refs"][uid]
            continue
        fetched = _fetch(search, old, source)
        if not fetched:
            if search.dry:
                continue
            raise ValueError("无法核实跟踪参考，请检查离线数据或接口状态")
        if not _safe_ref(fetched):
            raise ValueError("定点跟踪返回未核实的参考")
        new = dict(old, **fetched)
        new["stale"] = _elapsed(new.get("last_update"), 730, strict=True)
        new["license_risk"] = license_note(new, target_license)
        state["tracked_refs"][uid] = refreshed[uid] = new
        state["known_urls"].update([_uid(new), new["url"].rstrip("/").casefold()])
        if initial:
            continue
        diff = []
        if new.get("version") and new["version"] != old.get("version"):
            kind = "stdlib_feature" if new["kind"] == "stdlib" else "new_version"
            diff.append((kind, new["version"]))
        if new.get("archived") and not old.get("archived"):
            diff.append(("archived", "archived=true"))
        if new.get("license") != old.get("license"):
            diff.append(("license_changed", new.get("license") or "未知"))
        if new["stale"] and not old.get("stale"):
            diff.append(("stale_maintenance", "stale=true"))
        readme = bool(new.get("readme_hash") and old.get("readme_hash") and
                      old["readme_hash"] != new["readme_hash"])
        if readme:
            signals.append(uid)
        for key in new.get("candidate_keys") or ["project"]:
            if key != "project" and not _open(state["candidates"].get(key, {})):
                continue
            for kind, value in diff:
                changes.append(_change(key, uid, kind, value, new, readme_changed=readme,
                                       previous_version=old.get("version"), previous_license=old.get("license")))
    return changes, refreshed, signals


def _broad(search, state, p):
    candidates = {c["id"]: (key, c) for key, c in state["candidates"].items() if _open(c)}
    queries = list(state.get("queries", []))
    for cid, (_, c) in candidates.items():
        if not any(q["target"] == cid for q in queries):
            queries.extend(dict(provider=provider, target=cid, query=hint)
                           for hint in strings(c.get("search_hints")) for provider in search.cfg["providers"]
                           if provider != "pypi")
    if not any(q["target"] == "project" for q in queries):
        queries.extend(dict(provider=provider, target="project", query=hint)
                       for hint in project_hints(p, search.cfg, list(state["candidates"].values()))
                       for provider in search.cfg["providers"]
                       if provider != "pypi")
    known = state["known_urls"] | set(state["tracked_refs"])
    changes, seen = [], set()
    for q in queries:
        cid, provider = q["target"], q["provider"]
        # 广搜只重放净化后的公开接口查询，不为找变化先调用网页模型。
        if (provider == "web" or provider not in search.cfg["providers"]
                or (cid != "project" and cid not in candidates)):
            continue
        key = candidates[cid][0] if cid != "project" else "project"
        for hit in search.query(provider, q["query"], cid, check_quality=True):
            if not _safe_ref(hit):
                continue
            ref = dict(hit, status="verified", link_safe=True)
            uid = _uid(ref)
            if uid in known or ref["url"].rstrip("/").casefold() in known or (key, uid) in seen:
                continue
            seen.add((key, uid))
            _register(state, ref, None if key == "project" else key)
            changes.append(_change(key, uid, "new_reference", uid, ref))
        if search.queries[-1]["status"] not in ("模拟", "已查询", "缓存", "已拦截", "预演"):
            raise ValueError("广泛搜索未完成，保留旧基线")
    return changes


def _defer(row):
    # 仅存变化与已完成的评审。编号、命令、候选和参考卡片均由补发当轮重建。
    fields = ("candidate_key", "ref_uid", "change_type", "key_new_value", "fingerprint",
              "previous_version", "previous_license", "readme_changed", "manifests", "manifest_hash", "dependency_delta",
              "decision", "summary", *QUESTIONS)
    saved = {key: row[key] for key in fields if key in row}
    if row["change_type"] == "new_reference":
        saved["ref"] = row["ref"]
    return saved


def _due_alerts(state, refreshed, changes, profile):
    """先补发仍有效的旧提醒，已撤回、已解决或已被新证据替代的不再打扰用户。"""
    current = {(c["candidate_key"], c["ref_uid"], c["change_type"]): c["fingerprint"] for c in changes}
    for saved in state.get("pending_alerts", []):
        key, uid, kind = saved["candidate_key"], saved["ref_uid"], saved["change_type"]
        fp = saved["fingerprint"]
        if fp in state["dismissed"] or fp in state["reported_fingerprints"]:
            continue
        if key != "project" and not _open(state["candidates"].get(key, {})):
            continue
        if current.get((key, uid, kind), fp) != fp:
            continue
        value = saved["key_new_value"]
        if uid == "local":
            if kind in ("new_candidate", "evidence_changed") and state["candidates"][key]["evidence_hash"] != value:
                continue
            if kind == "dependency_changed":
                # 当前选中的候选可能已经不同，仍需核对旧提醒对应的原文件。
                paths = saved.get("manifests", [])
                expected = saved.get("manifest_hash") or digest({p: state["baseline_file_hashes"].get(p) for p in paths})
                if digest({p: profile["file_hashes"].get(p) for p in paths}) != expected:
                    continue
                saved = _defer(saved)  # 旧版提醒可能仍带有未经裁剪的依赖清单。
            yield dict(saved, ref=None)
            continue
        ref = refreshed.get(uid) or saved.get("ref")
        if not ref or not _safe_ref(ref):
            continue
        if kind in ("new_version", "stdlib_feature") and ref.get("version") != value:
            continue
        if kind == "license_changed" and (ref.get("license") or "未知") != value:
            continue
        if (kind == "archived" and not ref.get("archived")) or (kind == "stale_maintenance" and not ref.get("stale")):
            continue
        yield dict(saved, ref=ref)


def _prepare(pipe, state, changes, refreshed, p):
    pending, seen = [], set()
    for change in changes:
        fp, key = change["fingerprint"], change["candidate_key"]
        if fp in state["reported_fingerprints"]:
            state["reported_fingerprints"][fp]["last_seen"] = now()
            continue
        if fp in seen or fp in state["dismissed"]:
            continue
        seen.add(fp)
        candidate = dict(state["candidates"].get(key, dict(id="project", title="项目竞品",
                         status="verified", stable_key="project", evidence=p["entries"])))
        card = candidate.pop("card", {})
        # 旧卡片只提供背景，链接一律重建自本次定点结果。
        refs = [reference_view(row, p.get("license")) for row in refreshed.values()
                if key in row.get("candidate_keys", []) and _safe_ref(row)]
        card = dict(card, id=candidate["id"], refs=refs)
        # 新增量候选还没有普通侦察卡片。只使用本次复核的证据和参考。
        card.setdefault("status", candidate["status"])
        ref = change["ref"]
        if ref:
            change["ref"] = reference_view(ref, p.get("license"))
        cid = f"P{len(pending)+1:02}"
        change.update(id=cid, candidate_id=candidate["id"], candidate=candidate, card=card,
                      status="verified", title=candidate["title"], dismissed=False, dismiss_reason=None,
                      next_cmd=f'optiscout plan "{pipe.folder}" --from-patrol {cid}',
                      dismiss_cmd=f'optiscout dismiss {cid} "<理由>" --run-dir "{pipe.folder}"')
        pending.append(safe_data(change))
    return pending


def _judge(pipe, pending, doc, checkpoint):
    size = pipe.cfg["judge_batch_size"]
    answered = checkpoint.setdefault("answered", {})
    for i in range(0, len(pending), size):
        batch = pending[i:i + size]
        role_name, role_cfg = resolve_role(pipe.cfg, "patrol_judge")
        key = digest([batch, role_name, role_cfg, pipe.args.offline, pipe.args.dry_run])
        if key not in answered:
            # 同一批的依赖变化只发一份，已判定的补发项不会进入本批。
            payload = dict(changes=[])
            for change in batch:
                row = change.copy()
                if row.get("change_type") == "dependency_changed":
                    details = row.pop("dependency_delta")
                    manifests = row.pop("manifests")
                    row.pop("manifest_hash", None)
                    if "dependency_delta" not in payload:
                        paths = limited_rows(manifests, 24, 3000)
                        payload.update(dependency_delta=details, manifests=paths,
                                       manifests_omitted=len(manifests) - len(paths))
                payload["changes"].append(row)
            response = pipe.model("patrol_judge", payload)
            rows = response.get("decisions", response.get("changes", []))
            enabled = (not pipe.args.dry_run and role_name != "none"
                       and (not pipe.args.offline or role_name == "fake"))
            if not isinstance(rows, list):
                raise ValueError("巡逻判定格式错误")
            answers = []
            for c in batch:
                matches = [r for r in rows if isinstance(r, dict) and r.get("id") == c["id"]]
                row = matches[0] if len(matches) == 1 else {}
                if enabled and row.get("decision") not in ("act", "watch", "ignore"):
                    raise ValueError("巡逻批量判定缺项、重复或格式错误")
                fields = {k: row[k].strip() if isinstance(row.get(k), str) and row[k].strip() else "待确认"
                          for k in (*QUESTIONS, "summary")}
                decision = row.get("decision", "watch")
                if decision == "act" and not has_assessment(fields):
                    decision = "watch"
                if not enabled:
                    fields["summary"] = "未启用判定，待人工比较"
                answers.append(safe_data(dict(fields, decision=decision)))
            answered[key] = answers
            save(pipe.folder / "patrol_checkpoint.json", **checkpoint)
        doc["changes"].extend(dict(c, **a) for c, a in zip(batch, answered[key], strict=True))
        pipe.progress(min(i + size, len(pending)), len(pending))


def _render(doc):
    lines = ["# " + ("【未查完】" if doc["incomplete"] else "") + "巡逻报告", "", doc["summary"]]
    for c in doc["pushed"]:
        lines.extend(["", f"## {c['id']} · {text(c['title'])}", text(c["summary"]),
                      "问题　" + text(c["problem"]), "收益　" + text(c["expected_gain"]),
                      "代价　" + text(c["cost"]), "下一步　" + chr(96) + c["next_cmd"] + chr(96),
                      "驳回　" + chr(96) + c["dismiss_cmd"] + chr(96)])
    lines.extend(["", "## 变化记录"])
    for c in doc["changes"]:
        decision = "已驳回" if c["dismissed"] else {"act": "需处理", "watch": "继续关注", "ignore": "已忽略"}.get(c["decision"], c["decision"])
        value = c["key_new_value"]
        if c["change_type"] == "dependency_changed":
            value = "、".join(c.get("manifests", [])) or "依赖清单"
        lines.append(f"- {c['id']} · {decision} · {text(c['change_type'])} · {text(value)} · {text(c['summary'])}")
        if c.get("dependency_delta") and c["dependency_delta"] != doc["project_changes"].get("dependency_delta"):
            lines.extend("  - " + text(s) for s in description(c["dependency_delta"]))
        if c["change_type"] == "license_changed":
            lines.append("  " + text(c["ref"].get("license_risk")))
    delta = doc["project_changes"]
    lines.extend(["", "## 项目变化", "HEAD 变化　" + ("是" if delta["head_changed"] else "否"),
                  "依赖或配置文件变化　" + ("是" if delta["deps_changed"] else "否")])
    lines.extend("- " + text(s) for s in description(delta.get("dependency_delta")))
    for k, label in (("added", "新增"), ("modified", "修改"), ("deleted", "删除")):
        lines.append(f"- {label} {len(delta[k])} 项　" + "、".join(map(text, delta[k])))
    if doc.get("readme_signals"):
        lines.append("README 功能段变化仅供复核，不单独提醒。")
    result = "\n\n".join(lines) + "\n"
    return result.replace("无变化", "待核实") if doc["incomplete"] else result


def _output(folder, doc):
    doc = safe_data(doc)
    save(folder / "patrol.json", **doc)
    (folder / "patrol.md").write_text(_render(doc), "utf8")


def _latest_full(pipe):
    key = pipe.state["project_key"]
    runs = [Path(r["run_dir"]) for r in list_runs(pipe.cfg, project=key, kind="run", status="done")
            if r["project_key"] == key and r["simulated"] == pipe.state["simulated"]]
    for folder in sorted(runs, key=lambda f: (f / "state.json").stat().st_mtime_ns, reverse=True):
        if _complete(folder, key):
            saved = read(folder / "state.json")
            if patrol_state_name(saved) != patrol_state_name(pipe.state):
                continue
            opts = saved.get("run_options", {})
            if not opts.get("only"):
                return folder
    return None


def _initial(pipe, prior, checkpoint):
    if not checkpoint.get("initial_run"):
        checkpoint["initial_run"] = str(new_run(pipe.cfg, pipe.root))
        save(pipe.folder / "patrol_checkpoint.json", **checkpoint)
    options = replace(pipe.args, command="run", run_dir=checkpoint["initial_run"], only=None, baseline=False)
    child = Pipeline(options, pipe.cfg, budget=pipe.budget)
    # 普通报告可接受部分来源失败，巡逻基线不能。重查失败来源并复用成功的答卷和查询。
    stages = child.state["stages"]
    if stages.get("scout", {}).get("status") == "done":
        queries = optional(child.folder / "queries.json")
        if not queries or any(q["status"].startswith(("中断", "HTTP ", "检索失败")) for q in queries["queries"]):
            stages["scout"]["status"] = "partial"
            stages.pop("report", None)
    try:
        folder = child.execute()
    finally:
        pipe.state["tamper_warning"] = child.state.get("tamper_warning")
    return _seed(folder, prior)


def _baseline_fields(profile):
    return dict(baseline_head=profile["git"]["head"], baseline_file_hashes=profile["file_hashes"],
                baseline_dependencies_digest=digest(profile["dependencies"]),
                baseline_dependencies=profile["dependencies"], baseline_locks=profile.get("locked_dependencies", {}),
                baseline_unparsed=profile.get("unparsed_manifests", []))


def _patrol(pipe, path, p, source, doc, checkpoint, force_broad):
    state = optional(path) or {}
    base = Path(state.get("baseline_run") or ".")
    if not base.is_absolute():
        base = record_root(pipe.cfg) / base
    initial = not (state.get("baseline_run") and "baseline_file_hashes" in state and
                   _complete(base, p["project_key"]))
    doc["is_initial_baseline"] = initial
    latest = _latest_full(pipe)
    if initial:
        state, p = _seed(latest, state) if latest else _initial(pipe, state, checkpoint)
    elif latest and (latest / "state.json").stat().st_mtime_ns > (base / "state.json").stat().st_mtime_ns:
        # 后续完整侦察提供新的候选和文件快照。继续保留已核实的外部版本与历史决策。
        fresh, snapshot = _seed(latest, state)
        fresh["known_urls"].update(state["known_urls"])
        for uid, row in fresh["tracked_refs"].items():
            if uid in state["tracked_refs"]:
                fresh["tracked_refs"][uid] = dict(state["tracked_refs"][uid], candidate_keys=row["candidate_keys"])
        fresh.update(_baseline_fields(snapshot), last_wide_search=state.get("last_wide_search"))
        state = fresh
    else:
        state["known_urls"] = set(state["known_urls"])
    doc["baseline_run"] = state["baseline_run"]
    save(pipe.folder / "profile.json", **p)
    pipe.state["head"] = p["git"]["head"]
    changes = []
    if not initial:
        doc["project_changes"] = _diff(state, p)
        changes = _incremental(pipe, state, p, source, doc["project_changes"])
    search = Search(pipe.cfg["search"], pipe.folder, Sanitizer(pipe.root, pipe.cfg, p["git"]["remotes"]),
                    pipe.model, pipe.args.offline, pipe.args.dry_run, False, pipe.search_event,
                    record_root=pipe.cfg["record_root"], project_key=p["project_key"], refresh=True)
    pipe.event("patrol_track", "核实已跟踪参考", current=1, total=3)
    external, refreshed, signals = _track(search, state, source, initial, p.get("license"))
    doc["readme_signals"] = signals
    changes.extend(external)
    wide = force_broad or not state.get("last_wide_search") or _elapsed(
        state.get("last_wide_search"), pipe.cfg["patrol"]["broad_search_interval_days"])
    if not initial and wide:
        try:
            changes.extend(_broad(search, state, p))
        finally:
            save(pipe.folder / "queries.json", queries=safe_data(search.queries))
    # 旧提醒先占用编号，待判定的新变化从下一个编号开始，续跑时也不能串号。
    due = [] if initial else list(_due_alerts(state, refreshed, changes, p))
    prepared = _prepare(pipe, state, [*due, *changes], refreshed, p)
    deferred = {c["fingerprint"] for c in due}
    doc["changes"].extend(c for c in prepared if c["fingerprint"] in deferred)
    pending = [c for c in prepared if c["fingerprint"] not in deferred]
    pipe.event("patrol_compare", "已比较项目与公开参考", current=2, total=3, count=len(pending))
    _judge(pipe, pending, doc, checkpoint)
    timestamp = now()
    if not initial:
        state["pending_alerts"] = []
    for c in doc["changes"]:
        if c["decision"] == "act" and not has_assessment(c):
            c["decision"] = "watch"
        if c["decision"] == "act" and c["card"].get("status") == "verified":
            if len(doc["pushed"]) >= pipe.cfg["patrol"]["max_push"]:
                state["pending_alerts"].append(_defer(c))
                continue
            doc["pushed"].append(c)
        state["reported_fingerprints"][c["fingerprint"]] = dict(
            change_id=c["id"], first_seen=timestamp, last_seen=timestamp,
            decision=c["decision"], key_value=c["key_new_value"])
    doc["pending_count"] = len(state["pending_alerts"])
    if initial:
        doc["summary"] = "已记录当前版本，下次巡逻会列出变化。"
    elif doc["changes"]:
        doc["summary"] = f"本次新增 {len(pending)} 条变化，提醒 {len(doc['pushed'])} 条。"
        if doc["pending_count"]:
            doc["summary"] += f"还有 {doc['pending_count']} 条待提醒，下次巡逻优先处理。"
    elif doc["project_changes"].get("dependency_delta"):
        doc["summary"] = "依赖或配置文件有变化，本轮没有新的评审建议。"
    else:
        doc["summary"] = "本次巡逻已完成，没有发现需要提醒的新变化。"
    if checkpoint.get("answered"):
        checkpoint["changes"] = doc["changes"]
        save(pipe.folder / "patrol_checkpoint.json", **checkpoint)
    if pipe.args.dry_run:
        doc.update(summary="本次为预演，未更新对照基线。", pushed=[])
    state.update(_baseline_fields(p), baseline_run=str(pipe.folder), known_urls=sorted(state["known_urls"]),
                 last_tracked=timestamp, target=str(pipe.root))
    if initial or wide:
        state["last_wide_search"] = timestamp
    save(pipe.folder / "candidates.json", candidates=list(state["candidates"].values()), feature_gaps=[])
    return state


def run_patrol(options: RunOptions, cfg: dict | None = None, *, force_broad: bool = False,
               max_calls: int | None = None, max_input_chars: int | None = None) -> dict:
    options = replace(options, command="patrol")
    previous = None
    if options.run_dir:
        previous = optional(Path(options.run_dir) / "state.json")
        if previous:
            if previous.get("tamper_warning"):
                raise ValueError("只读检查发现变动，已保留现场，请使用新运行目录")
            if previous.get("status") == "done":
                raise ValueError("巡逻已经完成，请另建运行目录")
            saved = extract_resume_options(previous, folder=Path(options.run_dir))
            options = replace(options, offline=options.offline or saved["offline"],
                              dry_run=options.dry_run or saved["dry_run"], config=options.config or saved["config"])
            force_broad |= bool(previous.get("run_options", {}).get("broad"))
    cfg = cfg if cfg is not None else config(options.config)
    limits = cfg["patrol"]["budget"]
    budget = BudgetController(limits["max_calls"] if max_calls is None else max_calls,
                              limits["max_input_chars"] if max_input_chars is None else max_input_chars)
    pipe = Pipeline(options, cfg, budget=budget)
    if previous and patrol_state_name(previous) != patrol_state_name(pipe.state):
        raise ValueError("巡逻模式与原断点不一致，请使用原配置或另建运行目录")
    if pipe.state["simulated"] and not options.offline:
        # 混合配置可能仍含在线角色。只有原调用来源明确且未变化时才允许按原模式续跑。
        roles = ("analyst", "scout", "compare", "judge", "web", "patrol_judge")
        sources = digest([cfg["search"], *(resolve_role(cfg, role) for role in roles)])
        if previous and previous.get("patrol_sources") != sources:
            raise ValueError("无法确认模拟巡逻的原模型和检索配置，请另建运行目录")
        pipe.state["patrol_sources"] = sources
    pipe.retry_stage = bool(pipe.state["stages"].get("patrol"))
    pipe.state["run_options"]["broad"] = force_broad
    pipe.state.update(current_stage="patrol", incomplete=True, record_root=str(record_root(cfg)))
    pipe.state["progress"].update(stage_index=1, stage_total=1)
    stage = pipe.state["stages"]["patrol"] = dict(status="running", started=now(), finished=None)
    checkpoint = optional(pipe.folder / "patrol_checkpoint.json") or {}
    doc = dict(schema_version=1, project_key=None, baseline_run=None, is_initial_baseline=False, incomplete=True,
               summary="", pushed=[], changes=[], project_changes=dict(head_changed=False, added=[], modified=[],
                                                                        deleted=[], deps_changed=False))
    pipe.event("run_start", "开始巡逻", current=0, total=3)
    pipe.event("stage_start", "检查项目与巡逻基线")
    try:
        p, source = profile(pipe.root, cfg, record_root(cfg), compact=True)
        key = doc["project_key"] = p["project_key"]
        if pipe.state.get("project_key") not in (None, key):
            raise ValueError("目标项目身份已变化，请另建巡逻目录")
        pipe.state["project_key"] = key
        path = _project_dir(cfg, key) / patrol_state_name(pipe.state)
        with write_lock(path.parent):
            state = _patrol(pipe, path, p, source, doc, checkpoint, force_broad)
            doc.update(incomplete=False, budget=budget.snapshot())
            _output(pipe.folder, doc)
            stage.update(status="done", finished=now())
            pipe.state.update(status="done", finished=now(), incomplete=False)
            pipe.event("stage_done", "巡逻已完成", current=3, total=3)
            pipe.event("run_done", doc["summary"])
            if not options.dry_run and not pipe.state.get("tamper_warning"):
                save(path, **safe_data(state))
    except (Exception, KeyboardInterrupt) as exc:
        status = "partial" if isinstance(exc, (KeyboardInterrupt, BudgetExceeded)) else "failed"
        if isinstance(exc, BudgetExceeded):
            pipe.event("budget_exceeded", "预算不足，未查完，已保存断点")
        error = dict(type=type(exc).__name__, message=redact(exc) or "用户中断")
        stage.update(status=status, finished=now())
        pipe.state.update(status=status, incomplete=True, finished=now(), error=error)
        doc.update(incomplete=True, budget=budget.snapshot(), pushed=[], summary="检查尚未完成，基线未推进。")
        checkpoint["changes"] = doc["changes"]
        save(pipe.folder / "patrol_checkpoint.json", **checkpoint)
        _output(pipe.folder, doc)
        pipe.store()
        pipe.event("run_" + status, doc["summary"])
    if cfg["patrol"]["notify"] and pipe.state["status"] == "done" and not options.dry_run:
        for row in doc["pushed"]:
            pipe.event("patrol_notification", row["summary"], change_id=row["id"], next_cmd=row["next_cmd"])
    return safe_data(dict(doc, ok=pipe.state["status"] == "done", status=pipe.state["status"],
                          run_dir=str(pipe.folder), patrol=doc, error=pipe.state.get("error"),
                          stages=pipe.state["stages"], tamper_warning=pipe.state.get("tamper_warning"),
                          report_path=str(pipe.folder / "patrol.md")))



def dismiss_change(change_id: str, reason: str = "", *, cfg: dict | None = None,
                   target: str | Path | None = None, project_key: str | None = None,
                   run_dir: str | Path | None = None) -> dict:
    if not ID_RE.fullmatch(change_id):
        raise ValueError("变化编号无效")
    folder = check_path(Path(run_dir).resolve()) if run_dir else None
    run = read(folder / "state.json") if folder else {}
    saved = extract_resume_options(run, folder=folder)
    if cfg is None:
        cfg = {"record_root": run["record_root"]} if run.get("record_root") and not target else config(saved["config"])
    if target:
        root = check_path(Path(target).resolve())
        if not root.is_dir():
            raise ValueError("目标目录不存在")
        project_key = scan_project_key(root, extract_remotes(root))
    if not folder:
        for entry in list_runs(cfg, kind="patrol", status="done"):
            if project_key and project_key != entry["project_key"]:
                continue
            path = Path(entry["run_dir"])
            if any(c["id"] == change_id for c in (optional(path / "patrol.json") or {}).get("changes", [])):
                folder = path
                run = read(folder / "state.json")
                break
    if not folder or run.get("kind") != "patrol" or not _complete(folder, run["project_key"]):
        raise ValueError("找不到完整的巡逻记录，请指定 --run-dir")
    if project_key and project_key != run["project_key"]:
        raise ValueError("项目与巡逻目录不匹配")
    path = _project_dir(cfg, run["project_key"]) / patrol_state_name(run)
    if not path.is_file():
        raise ValueError("该模式尚无巡逻基线，请先重新巡逻")
    with write_lock(path.parent):
        state = read(path)
        doc = read(folder / "patrol.json")
        row = next((r for r in doc["changes"] if r["id"] == change_id), None)
        if not row:
            raise ValueError("找不到巡逻变化编号")
        fp = row["fingerprint"]
        state["dismissed"][fp] = dict(change_id=change_id, reason=redact(reason), dismissed_at=now(),
                                       evidence_key=row["key_new_value"], **{k: row[k] for k in
                                       ("candidate_key", "ref_uid", "change_type")})
        state["pending_alerts"] = [c for c in state.get("pending_alerts", []) if c["fingerprint"] != fp]
        waiting = {r["fingerprint"] for r in state["pending_alerts"]}
        doc["pending_count"] = sum(c["fingerprint"] in waiting for c in doc["changes"])
        row.update(dismissed=True, dismiss_reason=redact(reason))
        doc["pushed"] = [c for c in doc["pushed"] if c["fingerprint"] != fp]
        doc["summary"] = f"已驳回 {change_id}，本次还建议处理 {len(doc['pushed'])} 条。"
        if doc["pending_count"]:
            doc["summary"] += f"还有 {doc['pending_count']} 条待提醒。"
        save(path, **safe_data(state))
        _output(folder, doc)
    return dict(run_dir=str(folder), change_id=change_id, dismissed=True, reason=redact(reason))
