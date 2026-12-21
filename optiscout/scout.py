"""查询生成、来源核实、去重合并和竞品反馈。"""
import posixpath
import re
from datetime import date
from urllib.parse import urlsplit

from .privacy import SHA, safe_data, valid_url
from .scan import assign_id, stable_key, verify
from .vocab import GENERIC_PROJECT_WORDS, TECH

VERDICTS = {"replace_with_library", "adapt_implementation", "write_ourselves", "no_action"}
STDLIB_HOSTS = {"docs.python.org", "doc.rust-lang.org", "pkg.go.dev", "go.dev", "nodejs.org",
                "developer.mozilla.org", "docs.oracle.com", "learn.microsoft.com", "en.cppreference.com",
                "ruby-doc.org", "www.php.net", "developer.apple.com", "kotlinlang.org"}
KINDS = {"library", "repo", "article", "stdlib"}
_META_CATEGORIES = {"tests", "docs"}
_DEV_DEP_GROUPS = {"dev", "test", "tests", "devdependencies", "build", "lint", "typing"}
_TRIVIAL_LINES = {
    "return", "pass", "break", "continue", "else:", "try:", "finally:",
    'if __name__ == "__main__":', "if __name__ == '__main__':",
}
_PLUGIN_TERMS = {
    "vs code": "vscode",
    "claude code": "claude",
    "chrome": "chrome",
    "obsidian": "obsidian",
}
_TITLE_FEATURES = (
    ("去重", "deduplication"),
    ("缓存", "cache"),
    ("记忆化", "memoization"),
    ("重试", "retry"),
    ("退避", "backoff"),
    ("命令行", "argparse"),
    ("参数", "arguments"),
    ("解析", "parser"),
    ("并发", "concurrency"),
    ("异步", "async"),
    ("日志", "logging"),
    ("数据库", "database"),
    ("序列化", "serialization"),
    ("压缩", "compression"),
    ("限流", "ratelimit"),
    ("队列", "queue"),
    ("调度", "scheduler"),
    ("监控", "monitoring"),
    ("加密", "cryptography"),
    ("搜索", "search"),
)
_TOPIC_BUCKETS = {
    "cache": "cache", "caching": "cache", "lru": "cache", "lfu": "cache", "ttl": "cache",
    "lru_cache": "cache", "functools": "cache", "functools.lru_cache": "cache", "cachetools": "cache",
    "diskcache": "cache", "memoization": "cache", "memoizing": "cache", "cached": "cache",
    "cache_info": "cache", "缓存": "cache", "记忆化": "cache",
    "dedup": "dedup", "dedupe": "dedup", "deduplication": "dedup", "deduplicate": "dedup",
    "fromkeys": "dedup", "dict.fromkeys": "dedup", "unique_everseen": "dedup", "去重": "dedup",
    "retry": "retry", "retries": "retry", "backoff": "retry", "tenacity": "retry",
    "stamina": "retry", "p-retry": "retry", "重试": "retry", "退避": "retry",
    "cli": "cli", "argparse": "cli", "click": "cli", "typer": "cli", "docopt": "cli",
    "argv": "cli", "sys.argv": "cli", "commander": "cli", "yargs": "cli", "clap": "cli",
    "cobra": "cli", "命令行": "cli", "参数": "cli",
    "pytest": "tests", "unittest": "tests", "testing": "tests", "mock": "tests",
    "vitest": "tests", "jest": "tests", "测试": "tests",
    "logging": "logging", "loguru": "logging", "structlog": "logging", "winston": "logging",
    "pino": "logging", "日志": "logging",
    "async": "async", "asyncio": "async", "aiohttp": "async", "httpx": "async", "tokio": "async",
    "异步": "async",
}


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


QUESTIONS = ("problem", "expected_gain", "cost")


def has_detail(value):
    """只拦整项占位词，保留“预计……，待验证”之类有具体内容的说明。"""
    if not isinstance(value, str):
        return False
    clean = re.sub(r"[\s。.!！?？…，,：:、/\\_—-]+", "", value).casefold()
    return clean not in {"", "待确认", "待验证", "待核实", "待定", "待补充", "待人工确认", "待评估",
                         "未知", "不详", "暂无", "未提供", "未说明", "tbd", "todo", "na", "unknown", "null"}


def has_assessment(row):
    return all(has_detail(row.get(key)) for key in QUESTIONS)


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
    if not has_detail(problem):
        issues.append("缺少具体问题说明")
    if not has_detail(gain) or not has_detail(cost):
        issues.append("缺少收益或代价说明")
    return safe_data(dict(id=candidate["id"], verdict=verdict, refs=refs, reason=statement("reason") or "待确认",
                          stable_key=candidate.get("stable_key") or stable_key(candidate), problem=problem,
                          expected_gain=gain or "待确认", cost=cost or "待确认",
                          issues=issues, status="unverified" if issues else "verified"))


def strings(obj):
    return [s for s in obj if isinstance(s, str) and s.strip()][:5] if isinstance(obj, list) else []


def _query_executed(search):
    return bool(search.queries) and search.queries[-1]["status"] in ("已查询", "缓存", "模拟", "预演")


def collect(search, target, queries, packages, providers, *, fallback_queries=(), scope=None):
    hits = {}
    effective_scope = scope or ("project" if target == "project" else "candidate")
    primary_list = list(dict.fromkeys(q for q in queries if isinstance(q, str) and q.strip()))
    fallback_list = [q for q in dict.fromkeys(fallback_queries)
                     if isinstance(q, str) and q.strip() and q not in primary_list]
    for provider in providers:
        if provider == "pypi":
            for term in dict.fromkeys(packages):
                for hit in search.query(provider, term, target, check_quality=True, scope=effective_scope):
                    hits.setdefault(hit["url"], hit)
            continue
        ran = 0
        for term in primary_list:
            for hit in search.query(provider, term, target, check_quality=True, scope=effective_scope):
                hits.setdefault(hit["url"], hit)
            if _query_executed(search):
                ran += 1
        if ran == 0 and fallback_list:
            for term in fallback_list:
                for hit in search.query(provider, term, target, check_quality=True, scope=effective_scope):
                    hits.setdefault(hit["url"], hit)
                if _query_executed(search):
                    ran += 1
                    break
    return list(hits.values())


_HINT_NOISE_WORDS = frozenset("""
preserve order type types int integer integers signed str string list dict set tuple bool float bytes
time times membership complexity overhead trivial arithmetic hit hits miss misses rate expected behavior
positional argument arguments unit regression fixture fixtures patch sleep mock
""".split())


def _feature_tokens(text, *, lang=""):
    found = []
    for raw in str(text or "").casefold().split():
        tok = raw.strip(",;:()[]{}<>\"'")
        if not tok or tok == lang or tok in GENERIC_PROJECT_WORDS or tok in _HINT_NOISE_WORDS:
            continue
        if "." in tok:
            continue
        if tok in TECH:
            bucket = _TOPIC_BUCKETS.get(tok)
            if bucket and bucket in TECH and bucket not in GENERIC_PROJECT_WORDS:
                found.append(bucket)
            else:
                found.append(tok)
    return found


def project_hints(profile, cfg, candidates=()):
    if cfg.get("project_hints"):
        return strings(cfg["project_hints"])
    languages = sorted(profile.get("languages", {}), key=lambda k: -profile["languages"][k]["lines"])
    lang = next((v for v in languages if v not in ("其他", "Markdown", "JSON", "YAML", "TOML")), "").casefold()
    features = []

    def add_feature(term):
        t = str(term or "").strip().casefold()
        if t and t != lang and t in TECH and t not in GENERIC_PROJECT_WORDS and t not in _HINT_NOISE_WORDS and t not in features:
            features.append(t)

    plugins = []
    for plugin in profile.get("plugins") or []:
        mapped = _PLUGIN_TERMS.get(str(plugin).strip().casefold())
        if mapped:
            plugins.append(mapped)
            add_feature(mapped)

    deps = profile.get("dependencies") or []
    prod_deps = [d for d in deps if isinstance(d, dict) and str(d.get("group", "")).casefold() not in _DEV_DEP_GROUPS]
    for dep in (prod_deps or deps):
        if not isinstance(dep, dict):
            continue
        match = re.match(r"([@a-z0-9][a-z0-9._/-]*)", str(dep.get("spec") or "").strip().casefold())
        if match:
            add_feature(match[1])
        if len(features) >= 3:
            break

    level_rank = {"high": 3, "med": 2, "low": 1}
    ordered = sorted(
        (c for c in (candidates or ()) if isinstance(c, dict) and not is_secret(c)),
        key=lambda c: (
            c.get("category") not in _META_CATEGORIES,
            level_rank.get((c.get("impact") or {}).get("level") if isinstance(c.get("impact"), dict) else "", 0),
        ),
        reverse=True,
    )
    for c in ordered:
        picked = 0
        title = str(c.get("title") or "")
        for zh, en in _TITLE_FEATURES:
            if zh in title and en not in features:
                add_feature(en)
                picked += 1
                if picked >= 1:
                    break
        if picked == 0:
            for hint in strings(c.get("search_hints")):
                for tok in _feature_tokens(hint, lang=lang):
                    if tok not in features:
                        add_feature(tok)
                        picked += 1
                        break
                if picked >= 1:
                    break
        if len(features) >= 5:
            break

    if not features:
        return []
    prefix = [lang] if lang else []
    if plugins:
        extra = [f for f in features if f not in plugins][:2]
        return [" ".join([*prefix, *plugins[:1], *extra, "plugin"]).strip()]
    hints = [" ".join([*prefix, *features[:3]]).strip()]
    if len(features) >= 5:
        hints.append(" ".join([*prefix, *features[3:5]]).strip())
    return hints


def is_secret(item):
    return bool(item.get("secret_type")) or str(item.get("title")).startswith("疑似密钥")


def _parse_locations(item):
    parsed = []
    for loc in item.get("locations") or []:
        file, _, line = str(loc).replace("\\", "/").rpartition(":")
        match = re.fullmatch(r"([0-9]{1,10})(?:-([0-9]{1,10}))?", line)
        if file and match:
            start, end = int(match[1]), int(match[2] or match[1])
            parsed.append((posixpath.normpath(file), min(start, end), max(start, end)))
    return parsed


def _location_distance(item_a, item_b):
    locs_a, locs_b = _parse_locations(item_a), _parse_locations(item_b)
    best = None
    for fa, sa, ea in locs_a:
        for fb, sb, eb in locs_b:
            if fa != fb:
                continue
            dist = 0 if sa <= eb and sb <= ea else min(abs(sa - eb), abs(sb - ea))
            if best is None or dist < best:
                best = dist
    return best


def _evidence_lines(item):
    ev = item.get("evidence")
    parts = ev if isinstance(ev, list) else [ev]
    lines = []
    for part in parts:
        if not isinstance(part, str):
            continue
        for line in part.splitlines():
            norm = " ".join(line.split())
            if norm:
                lines.append(norm)
    return lines


def _evidence_overlap(item_a, item_b):
    ha, hb = item_a.get("evidence_hash"), item_b.get("evidence_hash")
    if ha and hb and ha == hb:
        return True
    la, lb = _evidence_lines(item_a), _evidence_lines(item_b)
    if not la or not lb:
        return False
    text_a, text_b = "\n".join(la), "\n".join(lb)
    if (len(text_a) >= 12 and text_a in text_b) or (len(text_b) >= 12 and text_b in text_a):
        return True
    sig_a = {line for line in la if len(line) >= 12 and line not in _TRIVIAL_LINES}
    sig_b = {line for line in lb if len(line) >= 12 and line not in _TRIVIAL_LINES}
    return bool(sig_a & sig_b)


def _canonical_ref_key(url=None, *, kind=None, name=None, package_name=None):
    if isinstance(url, str) and valid_url(url):
        u = urlsplit(url)
        host = (u.hostname or "").casefold().removeprefix("www.")
        path = u.path.rstrip("/").casefold()
        if host == "docs.python.org":
            match = re.search(r"/library/([a-z0-9_.]+)\.html$", path)
            if match:
                return "stdlib:python:" + match[1]
            return f"stdlib:python:{path}"
        if host == "pypi.org" and path.startswith("/project/"):
            pkg = path.removeprefix("/project/").split("/", 1)[0]
            if pkg:
                return "pypi:" + re.sub(r"[-_.]+", "-", pkg)
        if host in ("npmjs.com", "registry.npmjs.org") and path.startswith("/package/"):
            pkg = path.removeprefix("/package/")
            if pkg:
                return "npm:" + pkg
        if host == "github.com":
            parts = [p for p in path.split("/") if p]
            if len(parts) >= 2:
                return f"github:{parts[0]}/{parts[1]}"
        return f"{host}{path}"
    if kind == "library":
        pkg = str(package_name or name or "").strip().casefold()
        if pkg:
            return "lib:" + re.sub(r"[-_.]+", "-", pkg)
    return ""


def _pypi_package_from_url(url):
    if not isinstance(url, str) or not valid_url(url):
        return ""
    u = urlsplit(url)
    if (u.hostname or "").casefold().removeprefix("www.") == "pypi.org":
        path = u.path.strip("/").split("/")
        if len(path) >= 2 and path[0] == "project" and path[1]:
            return path[1].casefold()
    return ""


def _ref_keys(item, item_card=None):
    keys = set()
    if isinstance(item.get("url"), str):
        key = _canonical_ref_key(item.get("url"))
        if key:
            keys.add(key)
    for ref in (item_card or {}).get("refs") or []:
        if not isinstance(ref, dict):
            continue
        if ref.get("status", "verified") != "verified" or ref.get("link_safe") is False:
            continue
        if ref.get("kind") not in ("library", "stdlib", "repo"):
            continue
        key = _canonical_ref_key(ref.get("url"), kind=ref.get("kind"),
                                 name=ref.get("name"), package_name=ref.get("package_name"))
        if key:
            keys.add(key)
    return keys


def _topic_tokens(item):
    buckets = set()
    texts = [
        str(item.get("title") or ""),
        " ".join(strings(item.get("search_hints"))),
        str((item.get("impact") or {}).get("reason") or "") if isinstance(item.get("impact"), dict) else "",
    ]
    pkg = _pypi_package_from_url(item.get("url"))
    if pkg:
        texts.append(pkg)
    combined = " ".join(texts)
    low = combined.casefold()
    for word, bucket in _TOPIC_BUCKETS.items():
        if re.search(r"[\u4e00-\u9fff]", word):
            if word in combined:
                buckets.add(bucket)
        elif re.search(r"(?<![a-z0-9_])" + re.escape(word) + r"(?![a-z0-9_])", low):
            buckets.add(bucket)
    return buckets


def _match_score(candidate, cand_card, gap, gap_card):
    shared_refs = _ref_keys(candidate, cand_card) & _ref_keys(gap, gap_card)
    if candidate.get("category") in _META_CATEGORIES and gap.get("category") == "feature_gap":
        return 100 * len(shared_refs) if shared_refs else 0
    score = 100 * len(shared_refs)
    dist = _location_distance(candidate, gap)
    overlap = _evidence_overlap(candidate, gap)
    shared_topics = _topic_tokens(candidate) & _topic_tokens(gap)
    if dist is not None and dist <= 5 and (overlap or shared_topics):
        score += 50 + (30 if overlap else 0) + 10 * len(shared_topics) + (5 - dist)
    elif dist is not None and dist <= 10 and overlap and shared_topics:
        score += 40 + 10 * len(shared_topics)
    return score


def _evidence_strength(item, item_card=None):
    item_ok = item.get("status") == "verified"
    card_ok = (item_card.get("status") == "verified") if item_card is not None else True
    concrete_verify = bool(item.get("verify") and str(item.get("verify")).strip().lower() != "manual")
    impact = item.get("impact")
    level = {"high": 3, "med": 2, "low": 1}.get(impact.get("level") if isinstance(impact, dict) else "", 0)
    locs = min(len(item.get("locations") or []), 3)
    ev_len = len("\n".join(_evidence_lines(item))) >= 20
    ref_n = sum(1 for r in (item_card or {}).get("refs", [])
                if isinstance(r, dict) and r.get("status") == "verified")
    prefer_candidate = item.get("category") != "feature_gap"
    return (item_ok and card_ok, item_ok, concrete_verify, level, locs, ev_len, ref_n, prefer_candidate)


def _ref_richness(ref):
    return (
        ref.get("status") == "verified" and ref.get("link_safe") is not False,
        "#" in str(ref.get("url") or ""),
        bool(ref.get("version")),
        ref.get("stars") is not None,
        bool(ref.get("license")),
        len(str(ref.get("why_relevant") or "")),
    )


def _merge_refs(primary_refs, extra_refs):
    merged = []
    by_key = {}
    for ref in [*(primary_refs or ()), *(extra_refs or ())]:
        if not isinstance(ref, dict):
            continue
        key = _canonical_ref_key(ref.get("url"), kind=ref.get("kind"),
                                 name=ref.get("name"), package_name=ref.get("package_name")) or str(ref.get("url") or id(ref))
        if key not in by_key:
            by_key[key] = len(merged)
            merged.append(ref)
        else:
            idx = by_key[key]
            if _ref_richness(ref) > _ref_richness(merged[idx]):
                merged[idx] = ref
    return merged


def _pre_merge_gaps(candidates, gaps, peers):
    """compare 之后先合并同一文件位置相近且主题一致的差距，避免重复检索与重复评审。"""
    surviving = []
    extra_hits = {}
    extra_hints = {}
    extra_packages = {}
    peer_by_url = {p["url"]: p for p in peers if isinstance(p, dict) and isinstance(p.get("url"), str)}
    for gap in gaps:
        best_c, best_score = None, 0
        for c in candidates:
            if is_secret(c):
                continue
            score = _match_score(c, None, gap, None)
            if score > best_score:
                best_c, best_score = c, score
        if best_c is not None and _evidence_strength(best_c) >= _evidence_strength(gap):
            cid = best_c["id"]
            peer = peer_by_url.get(gap.get("url"))
            if peer:
                extra_hits.setdefault(cid, []).append(peer)
            for hint in strings(gap.get("search_hints")):
                extra_hints.setdefault(cid, []).append(hint)
            pkg = _pypi_package_from_url(gap.get("url"))
            if pkg:
                extra_packages.setdefault(cid, []).append(pkg)
            for pkg in strings(gap.get("packages")):
                extra_packages.setdefault(cid, []).append(pkg)
        else:
            surviving.append(gap)
    return surviving, extra_hits, extra_hints, extra_packages


def dedupe_feature_gaps(candidates, gaps, cards):
    """评审后再按位置/主题或相同推荐库合并重复差距：保留证据更强条目，合并另一条的参考。"""
    card_map = {c["id"]: dict(c) for c in cards if isinstance(c, dict) and c.get("id")}
    active_candidates = [c for c in candidates if not is_secret(c)]
    dropped_candidates = set()
    surviving_gaps = []

    for gap in gaps:
        gid = gap["id"]
        gcard = card_map.get(gid)
        best_target, best_score = None, 0
        for item in [c for c in active_candidates if c["id"] not in dropped_candidates] + surviving_gaps:
            score = _match_score(item, card_map.get(item["id"]), gap, gcard)
            if score > best_score:
                best_target, best_score = item, score
        if best_target is None:
            surviving_gaps.append(gap)
            continue
        tid = best_target["id"]
        tcard = card_map.get(tid)
        if _evidence_strength(best_target, tcard) >= _evidence_strength(gap, gcard):
            if tcard is not None and gcard is not None:
                tcard["refs"] = _merge_refs(tcard.get("refs"), gcard.get("refs"))
                merged_from = list(dict.fromkeys([*(tcard.get("merged_from") or []), gid]))
                tcard["merged_from"] = merged_from
            card_map.pop(gid, None)
        else:
            if gcard is not None and tcard is not None:
                gcard["refs"] = _merge_refs(gcard.get("refs"), tcard.get("refs"))
                merged_from = list(dict.fromkeys([*(gcard.get("merged_from") or []), tid]))
                gcard["merged_from"] = merged_from
            card_map.pop(tid, None)
            if best_target.get("category") == "feature_gap":
                surviving_gaps = [g for g in surviving_gaps if g["id"] != tid]
            else:
                dropped_candidates.add(tid)
            surviving_gaps.append(gap)

    kept_ids = {c["id"] for c in candidates if c["id"] not in dropped_candidates} | {g["id"] for g in surviving_gaps}
    ordered_cards = [card_map[c["id"]] for c in cards if c["id"] in kept_ids and c["id"] in card_map]
    return surviving_gaps, ordered_cards, sorted(dropped_candidates)


def scout(profile, candidates, search, model, source, cfg, *, limit, only,
          max_feature_gaps=5, judge_batch_size=8, progress=None, judge_enabled=True, previous_project=None):
    cards, seen = [], {c["id"] for c in candidates}
    context = {key: profile[key] for key in ("languages", "plugins", "license")}
    languages = set(profile["languages"])
    providers = [name for name in cfg["providers"]
                 if (name != "pypi" or "Python" in languages) and
                 (name != "crates" or "Rust" in languages) and (name != "go" or "Go" in languages) and
                 (name != "npm" or languages.intersection({"JavaScript", "TypeScript", "Vue"}))]
    non_secret = [c for c in candidates if not is_secret(c)]
    proj_hints = project_hints(profile, cfg, non_secret)
    candidate_briefs = [dict(id=c["id"], title=c.get("title"), category=c.get("category"),
                             hints=strings(c.get("search_hints"))) for c in non_secret]
    project = {}
    if previous_project is not None:
        peers = previous_project["competitors"]
        comparison = {"comparisons": previous_project["comparisons"]}
    elif providers:
        project = model("scout", dict(project=context, hints=proj_hints,
                                      candidates=candidate_briefs, scope="project"))
        queries = strings(project.get("queries")) or proj_hints
        peers = collect(search, "project", queries, strings(project.get("packages")), providers,
                        fallback_queries=proj_hints, scope="project")
    else:
        peers = []
    if peers and previous_project is None:
        existing_briefs = [dict(id=c["id"], category=c.get("category"), title=c.get("title"),
                                locations=c.get("locations")) for c in non_secret]
        comparison = model("compare", dict(project=context, entries=profile["entries"],
                                           snippets=source, competitors=peers,
                                           existing_candidates=existing_briefs))
    elif previous_project is None:
        comparison = {"comparisons": [], "feature_gaps": []}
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

    gaps, extra_hits, extra_hints, extra_packages = _pre_merge_gaps(candidates, gaps, peers)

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

    pre_items = project.get("items") if isinstance(project.get("items"), dict) else {}
    by_id = {k: v for k, v in pre_items.items() if isinstance(v, dict)}
    need_batch = []
    for item in pending:
        cid = item["id"]
        if cid in by_id:
            continue
        # 批量结果缺少个别编号时，已有查词线索就直接走同一净化入口。
        if pre_items and (strings(item.get("search_hints")) or strings(item.get("packages"))):
            by_id[cid] = dict(queries=strings(item.get("search_hints")),
                              packages=strings(item.get("packages")))
            continue
        need_batch.append(item)
    if need_batch and providers:
        batch = [dict(id=c["id"], title=c.get("title"), category=c.get("category"),
                      hints=strings(c.get("search_hints"))) for c in need_batch]
        generated = model("scout", dict(scope="candidates_batch", project=context, candidates=batch))
        more = generated.get("items")
        if isinstance(more, dict):
            for k, v in more.items():
                if isinstance(v, dict):
                    by_id[k] = v

    jobs = []
    for item in pending:
        cid = item["id"]
        proposal = by_id.get(cid)
        if not isinstance(proposal, dict):
            proposal = {}
        proposed_queries = strings(proposal.get("queries"))
        item_hints = strings(item.get("search_hints")) + extra_hints.get(cid, [])
        queries = proposed_queries or item_hints
        fallback = item_hints if proposed_queries else []
        packages = strings(proposal.get("packages")) + extra_packages.get(cid, [])
        hits = collect(search, cid, queries, packages, providers,
                       fallback_queries=fallback, scope="candidate")
        if item.get("category") == "feature_gap":
            for p in peers:
                if p["url"] == item.get("url") and all(h.get("url") != p["url"] for h in hits):
                    hits.append(p)
        for p in extra_hits.get(cid, []):
            if all(h.get("url") != p["url"] for h in hits):
                hits.append(p)
        jobs.append(dict(candidate=item, results=hits))
    size = min(10, judge_batch_size)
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
    gaps, cards, merged_ids = dedupe_feature_gaps(candidates, gaps, cards)
    verified_peers = []
    for peer in peers:
        safe = (valid_url(peer.get("url")) and peer.get("link_safe") is not False
                and peer.get("status") == "verified")
        verified_peers.append(dict(peer, status="verified" if safe else "unverified", link_safe=safe))
    return dict(cards=cards, competitors=verified_peers, comparisons=comparisons,
                feature_gaps=gaps, merged_ids=merged_ids)
