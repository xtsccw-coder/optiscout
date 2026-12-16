"""查询生成、来源核实和竞品反馈。"""
import re
from datetime import date
from urllib.parse import urlsplit

from .privacy import SHA, safe_data, valid_url
from .scan import assign_id, stable_key, verify

VERDICTS = {"replace_with_library", "adapt_implementation", "write_ourselves", "no_action"}
STDLIB_HOSTS = {"docs.python.org", "doc.rust-lang.org", "pkg.go.dev", "go.dev", "nodejs.org",
                "developer.mozilla.org", "docs.oracle.com", "learn.microsoft.com", "en.cppreference.com",
                "ruby-doc.org", "www.php.net", "developer.apple.com", "kotlinlang.org"}
KINDS = {"library", "repo", "article", "stdlib"}


def is_stdlib_url(url):
    if not valid_url(url):
        return False
    u = urlsplit(url)
    if u.hostname in ("go.dev", "pkg.go.dev"):
        path = u.path.strip("/")
        if u.hostname == "go.dev" and path.startswith("pkg/"):
            path = path[4:]
        return bool(re.fullmatch(r"[a-z][a-z0-9_]*(?:/[a-z0-9_]+)*", path))
    return u.hostname in STDLIB_HOSTS


def maintenance(hit):
    if hit.get("archived"):
        return "高，仓库已归档"
    try:
        age = (date.today() - date.fromisoformat(hit["last_update"][:10])).days
        if age > 730:
            return "高，超过两年未更新"
        if age >= 0:
            return "近两年有更新，仍需检查维护质量"
    except (ValueError, KeyError, TypeError):
        pass
    return "更新时间未知"


def license_note(hit, target):
    license_id = str(hit.get("license") or "未知")
    if re.search(r"(?i)(?<!L)\b(?:A?GPL)(?:[-_ ]?v?[123](?:\.0)?\+?(?![A-Za-z0-9])|\b)|GNU\s+(?:Affero\s+)?General\s+Public", license_id):
        return "GPL/AGPL 只借思路，禁止照抄"
    if hit.get("kind") == "stdlib":
        return "优先通过标准接口调用，复核运行时版本和许可"
    if not target or license_id in ("未知", "NOASSERTION", "NONE"):
        return "许可信息不足，禁止直接复制，需人工确认"
    if license_id == target and license_id in ("MIT", "Apache-2.0", "BSD-3-Clause", "BSD-2-Clause"):
        return "与目标同许可，保留版权声明并核对附加条款"
    return f"目标 {target}，参考 {license_id}，兼容性需人工确认"


def card(candidate, answer, results, target_license, *, tracked_results=()):
    found = {r["url"]: r for r in results if valid_url(r.get("url"))}
    for hit in tracked_results:
        if hit.get("status") == "verified" and hit.get("link_safe") is not False and valid_url(hit.get("url")):
            found.setdefault(hit["url"], hit)
    refs, issues = [], []
    proposed = answer.get("refs", [])
    if not isinstance(proposed, list):
        issues.append("参考格式错误")
        proposed = []
    for ref in proposed:
        if not isinstance(ref, dict):
            issues.append("参考格式错误")
            continue
        url = ref.get("url")
        hit = found.get(url, {}) if isinstance(url, str) else {}
        kind = hit.get("kind", ref.get("kind"))
        valid = (valid_url(url) and isinstance(kind, str) and kind in KINDS and
                 (bool(hit) or (kind == "stdlib" and is_stdlib_url(url))))
        valid = (valid and hit.get("link_safe") is not False and ref.get("link_safe") is not False
                 and hit.get("status", "verified") == "verified")
        if not valid:
            issues.append("链接不在本次结果中或格式错误")
        obj = dict(name=hit.get("name") or ref.get("name") or "未命名", url=url, kind=kind,
                   why_relevant=ref.get("why_relevant") or "待人工比较",
                   status="verified" if valid else "unverified", link_safe=valid)
        for field in ("stars", "last_update", "license", "pinned_sha", "archived", "version", "repo_id", "package_name",
                      "full_name", "default_branch", "readme_hash", "etag", "readme_etag"):
            obj[field] = hit.get(field)
        if kind == "library" and not obj["package_name"]:
            obj["package_name"] = hit.get("name")
        if not SHA.fullmatch(str(obj["pinned_sha"])):
            obj["pinned_sha"] = None
        obj["license_risk"] = license_note(obj, target_license)
        obj["maintenance_risk"] = maintenance(obj) if kind != "stdlib" else "随运行时维护"
        if ref.get("license_risk"):
            obj["license_risk"] += "。评审意见 " + str(ref["license_risk"])
        if ref.get("maintenance_risk"):
            obj["maintenance_risk"] += "。评审意见 " + str(ref["maintenance_risk"])
        refs.append(obj)
    verdict = answer.get("verdict")
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        issues.append("无有效判定")
        verdict = "no_action"
    if verdict in {"replace_with_library", "adapt_implementation"} and not refs:
        issues.append("建议缺少来源")
    if candidate["status"] != "verified":
        issues.append("原候选未核实")
    def statement(key):
        field = answer.get(key)
        return field.strip() if isinstance(field, str) else ""

    impact = candidate.get("impact")
    fallback = impact.get("reason") if isinstance(impact, dict) else None
    problem = statement("problem") or fallback or "待确认"
    gain, cost = statement("expected_gain"), statement("cost")
    if not gain or not cost:
        issues.append("缺少收益或代价说明")
    return safe_data(dict(id=candidate["id"], verdict=verdict, refs=refs, reason=statement("reason") or "待确认",
                          stable_key=candidate.get("stable_key") or stable_key(candidate), problem=problem,
                          expected_gain=gain or "待确认", cost=cost or "待确认",
                          issues=issues, status="unverified" if issues else "verified"))


def strings(obj):
    return [s for s in obj if isinstance(s, str) and s.strip()][:5] if isinstance(obj, list) else []


def collect(search, target, queries, packages, providers):
    hits = {}
    for provider in providers:
        terms = packages if provider == "pypi" else queries
        for term in dict.fromkeys(terms):
            for hit in search.query(provider, term, target):
                hits.setdefault(hit["url"], hit)
    return list(hits.values())


def project_hints(profile, cfg):
    if cfg["project_hints"]:
        return strings(cfg["project_hints"])
    languages = sorted(profile["languages"], key=lambda k: -profile["languages"][k]["lines"])
    lang = next((v for v in languages if v not in ("其他", "Markdown", "JSON", "YAML", "TOML")), "")
    return [" ".join([lang, *profile["plugins"], "plugin" if profile["plugins"] else "tools"]).strip()]


def is_secret(item):
    return bool(item.get("secret_type")) or str(item.get("title")).startswith("疑似密钥")


def scout(profile, candidates, search, model, source, cfg, *, limit, only,
          max_feature_gaps=5, judge_batch_size=5, progress=None, judge_enabled=True):
    cards, seen = [], {c["id"] for c in candidates}
    context = {key: profile[key] for key in ("languages", "plugins", "license")}
    languages = set(profile["languages"])
    providers = [name for name in cfg["providers"]
                 if (name != "pypi" or "Python" in languages) and
                 (name != "npm" or languages.intersection({"JavaScript", "TypeScript", "Vue"}))]
    project = model("scout", dict(project=context, hints=project_hints(profile, cfg),
                                  candidates=[c.get("title") for c in candidates if not is_secret(c)], scope="project"))
    queries = strings(project.get("queries")) or project_hints(profile, cfg)
    peers = collect(search, "project", queries, strings(project.get("packages")), providers)
    comparison = model("compare", dict(project=context, entries=profile["entries"],
                                        snippets=source, competitors=peers))
    gaps, comparisons = [], []
    peer_urls = {p["url"] for p in peers}
    if not all(isinstance(comparison.get(k, []), list) for k in ("comparisons", "feature_gaps")):
        raise ValueError("竞品比较结果格式错误")
    for row in comparison.get("comparisons", []):
        if isinstance(row, dict):
            comparisons.append(dict(safe_data(row), status="verified" if isinstance(row.get("url"), str)
                                    and row["url"] in peer_urls else "unverified"))
    for row in comparison.get("feature_gaps", []):
        if not isinstance(row, dict) or only or len(gaps) >= max_feature_gaps:
            continue
        row["category"] = "feature_gap"
        item = verify(row, source)
        assign_id(item, seen, f"gap-{len(gaps)+1}")
        if not isinstance(row.get("url"), str) or row.get("url") not in peer_urls:
            item.update(status="unverified")
            item["issues"].append("竞品来源未核实")
        gaps.append(item)

    pending = []
    for item in candidates + gaps:
        if is_secret(item):
            manual = card(item, {"verdict": "no_action", "reason": "疑似密钥需人工处理",
                                 "expected_gain": "待确认", "cost": "待确认"}, [], profile["license"])
            manual.update(status="unverified")
            manual["issues"].append("已跳过疑似密钥")
            cards.append(manual)
        else:
            pending.append(item)
    batch = [dict(id=c["id"], title=c.get("title"), category=c.get("category"),
                  hints=strings(c.get("search_hints"))) for c in pending]
    generated = model("scout", dict(scope="candidates_batch", project=context, candidates=batch)) if batch else {}
    by_id = generated.get("items")
    if not isinstance(by_id, dict):
        by_id = {}
    jobs = []
    for item in pending:
        proposal = by_id.get(item["id"])
        if not isinstance(proposal, dict):
            proposal = {}
        queries = strings(proposal.get("queries")) or strings(item.get("search_hints"))
        hits = collect(search, item["id"], queries, strings(proposal.get("packages")), providers)
        if item.get("category") == "feature_gap":
            hits += [p for p in peers if p["url"] == item.get("url")]
        jobs.append(dict(candidate=item, results=hits))
    size = min(5, judge_batch_size)
    for offset in range(0, len(jobs), size):
        group = jobs[offset:offset+size]
        answer = model("judge", dict(items=group, target_license=profile["license"]))
        rows = answer.get("cards")
        if not isinstance(rows, list):
            rows = []
        for i, job in enumerate(group, offset + 1):
            item, hits = job["candidate"], job["results"]
            matches = [r for r in rows if isinstance(r, dict) and r.get("id") == item["id"]]
            judged = matches[0] if len(matches) == 1 else {}
            result = card(item, judged, hits, profile["license"])
            if not judge_enabled:
                reason = "未启用判定，待人工比较"
                result.update(status="unverified", verdict="no_action", reason=reason, refs=safe_data(hits),
                              issues=[reason])
            elif not judged or not isinstance(judged.get("reason"), str) or not judged["reason"].strip() or "refs" not in judged:
                result.update(status="unverified")
                result["issues"].append("批量判定缺失、重复或格式错误" if not judged else "缺少理由或参考字段")
            cards.append(result)
            if progress:
                progress(i, len(jobs))
    verified_peers = []
    for peer in peers:
        safe = (valid_url(peer.get("url")) and peer.get("link_safe") is not False
                and peer.get("status") == "verified")
        verified_peers.append(dict(peer, status="verified" if safe else "unverified", link_safe=safe))
    return dict(cards=cards, competitors=verified_peers, comparisons=comparisons, feature_gaps=gaps)
