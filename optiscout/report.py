"""只从本地记录生成报告，不执行候选中的验证命令。"""
import re

from .privacy import detect_secret, redact, safe_data, valid_url
from .records import improvements
from .scan import stable_key
from .scout import has_assessment, license_note, maintenance

LABELS = dict(replace_with_library="改用现成库", adapt_implementation="借鉴实现",
              write_ourselves="自行实现", no_action="暂不处理")
LEVEL = {"high": 3, "med": 2, "low": 1}
VERDICT = {"pass": "通过", "rework": "需返工", "reject": "拒绝"}
SEVERITY = {"critical": "严重", "blocker": "阻断", "major": "重大", "high": "高",
            "medium": "中", "low": "低", "info": "提示", "严重": "严重"}
CATEGORIES = dict(performance="性能", correctness="正确性", reinvented_wheel="重复造轮子",
                  architecture="架构", security="安全", tests="测试", dx="开发体验",
                  docs="文档", feature_gap="功能差距")


def text(value):
    s = redact("待确认" if value is None else str(value)).replace("\r", " ").replace("\n", " ").replace("\t", " ")
    s = re.sub(r"[\x00-\x1f\x7f-\x9f]", "", s)
    s = re.sub(r"([\\|\[\]*_~#\x60<])", r"\\\1", s)
    return re.sub(r"^(\s*)>", r"\1\\>", s)


def link(ref):
    name = text(ref.get("name", "未命名"))
    url = ref.get("url")
    if ref.get("status") == "verified" and ref.get("link_safe") is not False and valid_url(url):
        return f"[{name}](<{url}>)"
    return name + "（链接未核实）"


def level_name(val):
    return {"high": "高", "med": "中", "low": "低"}.get(str(val), text(val or "未知"))


def value(item):
    impact = item.get("impact")
    level = impact.get("level") if isinstance(impact, dict) else None
    return (item["status"] == "verified", LEVEL.get(str(level), 0),
            -LEVEL.get(str(item.get("risk")), 4), -LEVEL.get(str(item.get("effort")), 4))


def reference_view(ref, target):
    fields = ("name", "url", "kind", "status", "license", "stars", "last_update", "version",
              "pinned_sha", "archived", "repo_id", "package_name")
    row = {k: ref.get(k) for k in fields}
    rule = license_note(ref, target)
    upkeep = maintenance(ref)
    explicit_unsafe = ref.get("link_safe") is False
    row.update(link_safe=(not explicit_unsafe) and ref.get("status") == "verified" and valid_url(ref.get("url")),
               license_risk=ref.get("license_risk") or rule, maintenance_risk=ref.get("maintenance_risk") or upkeep,
               why_relevant=ref.get("why_relevant") or "待确认")
    row["license_level"] = ("danger" if "禁止照抄" in rule else "ok" if
                            ref.get("kind") == "stdlib" or "同许可" in rule else "warn")
    row["maintenance_level"] = ("danger" if upkeep.startswith("高") else "ok" if
                                upkeep.startswith("近两年") else "unknown")
    return row


def _replacement_source(ref):
    return (ref.get("kind") in ("library", "stdlib", "repo")
            and ref.get("status") == "verified" and ref.get("link_safe") is True)


def build_report_data(profile, items, refs, queries, *, run_dir=None) -> dict:
    cards = {c["id"]: c for c in refs.get("cards", [])}
    rows, adopt, unverified, rejected = [], [], [], []
    counts = dict(total=len(items), verified=0, unverified=0, **dict.fromkeys(LABELS, 0))
    folder = f'"{run_dir}"' if run_dir is not None else "<运行目录>"
    succeeded_pairs = {(q["target"], q["provider"]) for q in queries
                       if q["status"] in ("已查询", "缓存", "模拟")}
    queries_by_target = {}
    for q in queries:
        queries_by_target.setdefault(q["target"], []).append(q)
    for rank, c in enumerate(sorted(items, key=value, reverse=True), 1):
        cid = c["id"]
        card = cards.get(cid, {})
        impact = c.get("impact") if isinstance(c.get("impact"), dict) else {}
        verdict = card.get("verdict") or "no_action"
        evidence = c.get("evidence")
        secret = c.get("secret_type") or detect_secret(evidence)
        status = "verified" if not secret and c["status"] == card.get("status") == "verified" else "unverified"
        assessment_issues = []
        if status == "verified" and verdict != "no_action" and not has_assessment(card):
            status = "unverified"
            assessment_issues.append("问题、收益或代价尚未说明，暂不推荐")
        counts[status] += 1
        if status == "verified":
            counts[verdict] += 1
        sources = [reference_view(r, profile.get("license")) for r in card.get("refs", [])]
        target_queries = queries_by_target.get(cid, [])
        search_skipped = None
        if target_queries and all(q["status"] not in ("已查询", "缓存", "模拟") for q in target_queries):
            all_reasons = [r for q in target_queries for r in (q.get("reasons") or [])]
            if "净化后信息不足" in all_reasons:
                search_skipped = "净化后信息不足，已跳过外部检索"
            else:
                search_skipped = "外部查询均被拦截或未完成"
        row = dict(rank=rank, id=cid, category=c.get("category"),
                   category_label=CATEGORIES.get(str(c.get("category")), "未知"),
                   title=c.get("title") or "未命名建议", verdict=verdict,
                   verdict_label=LABELS[verdict] if card else "待评审", status=status,
                   impact=impact, effort=c.get("effort"), risk=c.get("risk"),
                   locations=c.get("locations") or [], evidence_redacted_type=secret,
                   evidence=f"[疑似密钥:{secret}]" if secret else evidence, verify=c.get("verify") or "manual",
                   problem=card.get("problem") or impact.get("reason") or "待确认",
                   expected_gain=card.get("expected_gain") or "待确认", cost=card.get("cost") or "待确认",
                   reason=card.get("reason") or "待确认", issues=c.get("issues", []) + card.get("issues", []) + assessment_issues,
                   stable_key=c.get("stable_key") or card.get("stable_key") or stable_key(c), refs=sources,
                   has_gpl_warning=any(r["license_level"] == "danger" for r in sources),
                   search_skipped_reason=search_skipped,
                   next_cmd=f"optiscout plan {folder} --only {cid}")
        rows.append(row)
        if status != "verified":
            unverified.append(row)
        elif verdict == "no_action":
            rejected.append(row)
        elif verdict == "replace_with_library":
            for r in sources:
                if _replacement_source(r):
                    adopt.append(dict(r, id=cid, title=row["title"]))
    competitors = {}
    for peer in refs.get("competitors", []):
        explicit_unsafe = peer.get("link_safe") is False
        peer_verified = peer.get("status") == "verified" and not explicit_unsafe and valid_url(peer.get("url"))
        st = "verified" if peer_verified else "unverified"
        competitors[peer["url"]] = dict(peer, description=peer.get("description") or "无简介",
                                        difference="待确认", status=st,
                                        link_safe=peer_verified)
    for row in refs.get("comparisons", []):
        url = row.get("url")
        if not isinstance(url, str):
            url = ""
        existing = competitors.get(url, {})
        explicit_unsafe = existing.get("link_safe") is False or row.get("link_safe") is False
        peer_ok = bool(existing) and existing.get("status") == "verified"
        st = "verified" if (peer_ok and row.get("status") == "verified" and not explicit_unsafe and valid_url(url)) else "unverified"
        competitors[url] = {**existing, **row, "description": existing.get("description") or "无简介",
                            "difference": row.get("difference") or "待确认",
                            "status": st,
                            "link_safe": st == "verified" and valid_url(url)}
        if competitors[url]["status"] != "verified":
            unverified.append(dict(title="竞品来源待确认", name=row.get("name")))
    for q in queries:
        if q["status"] not in ("已查询", "缓存", "模拟"):
            if q["provider"] != "pypi" and (q["target"], q["provider"]) in succeeded_pairs and q["status"] == "已拦截":
                continue
            detail = "、".join(q.get("reasons") or [])
            reason = f"{q['status']}（{detail}）" if detail else q["status"]
            unverified.append(dict(title="检索未核实", id=q["target"], provider=q["provider"], reason=reason))
    top = [r for r in rows if r["status"] == "verified" and r["verdict"] != "no_action"][:3]
    actionable = sum(1 for r in rows if r["status"] == "verified" and r["verdict"] != "no_action")
    replace_n = len({r["id"] for r in adopt})
    proj_name = profile.get("name") or "当前项目"
    if top:
        extra = f"（其中 {replace_n} 条可直接改用现成库）" if replace_n else ""
        summary = (
            f"共扫描 {proj_name}（{profile.get('files') or 0} 个文件 / {profile.get('lines') or 0} 行），"
            f"核实 {actionable} 条值得处理的建议{extra}，建议优先处理“{top[0]['title']}”。"
        )
    else:
        summary = (
            f"共扫描 {proj_name}（{profile.get('files') or 0} 个文件 / {profile.get('lines') or 0} 行），"
            f"共 {len(rows)} 条记录，暂无已核实且值得立即处理的改进。"
        )
    fields = ("name", "files", "lines", "license", "languages", "plugins", "entries", "tests",
              "git", "baseline", "project_key", "excerpt_coverage")
    view = {key: profile.get(key) for key in fields}
    view["baseline"] = view.get("baseline") or []
    data = safe_data(dict(schema_version=1, count=len(rows), summary=summary, counts=counts, profile=view,
                          simulated=bool(refs.get("simulated")), items=rows, top3=top, adopt_libraries=adopt,
                          competitors=list(competitors.values()), unverified=unverified, rejected=rejected))
    data["markdown"] = redact(render(data, len(profile.get("dependencies", []))))
    if run_dir:
        attach_improvements(data, run_dir)
    return data


def attach_improvements(data, folder, *, rows=None):
    marker = "\n## 改进与交叉审查\n"
    md = data["markdown"].partition(marker)[0]
    rows = data["improvements"] = safe_data(improvements(folder) if rows is None else rows)
    if rows:
        md += marker
    for row in rows:
        cleaned = bool(row.get("worktree_cleaned")) or row.get("status") == "discarded"
        md += "\n### " + text(row["plan_id"]) + "\n\n"
        md += "- 结论　" + text(row.get("action_blocked") or row.get("summary")) + "\n"
        rounds = row.get("rounds") if isinstance(row.get("rounds"), list) else []
        attempts = [r for r in rounds if isinstance(r, dict) and r.get("attempt")]
        if attempts:
            md += "- 各轮尝试\n"
            for item in attempts:
                dec = "保留" if item.get("kept") else "未保留"
                tag = "（换思路）" if item.get("pivot") else "（换思路（旧版））" if item.get("fork") else ""
                md += f"  - 第 {text(item.get('round'))} 轮　{dec}{tag}　{text(item.get('attempt'))}\n"
        if not cleaned and row.get("worktree"):
            md += "- 工作树　" + _code_line(row.get("worktree")) + "\n"
        md += "- 验证　" + text(row.get("verification")) + "\n"
        review = row.get("review") if isinstance(row.get("review"), dict) else {}
        md += "- 审查　" + VERDICT.get(str(review.get("verdict")), "待审查") + "\n"
        for issue in review.get("issues", []) if isinstance(review.get("issues"), list) else []:
            if isinstance(issue, dict):
                md += "  - " + SEVERITY.get(str(issue.get("severity")), "待定") + "　" + text(issue.get("message")) + "\n"
        discard_title = row.get("discard_label") or (
            "清理工作树（不影响已合并代码）" if row.get("status") == "adopted" else "放弃并清理"
        )
        for key, label in (("evidence_path", "证据"), ("resume_cmd", "续跑"), ("adopt_cmd", "采纳合并"),
                           ("discard_cmd", discard_title)):
            if row.get(key):
                md += f"- {label}　" + _code_line(row[key]) + "\n"
    data["markdown"] = md


def report(profile, items, refs, queries, *, run_dir=None):
    return build_report_data(profile, items, refs, queries, run_dir=run_dir)["markdown"]


def _code_line(cmd: str) -> str:
    clean = str(cmd or "").replace("\n", " ").replace("\r", " ").replace("`", "'")
    return f"`{clean}`"


def render(data, dep_count):
    profile = data["profile"]
    git = profile["git"] or {}
    lines = [f"# {text(profile.get('name') or '项目')} 检查报告", ""]
    if data["simulated"]:
        lines += ["> 演示数据：本次运行使用模拟后端或离线样例，结论不能当作真实调研结果。", ""]
    lines += [text(data["summary"]), "", "## 优先建议", ""]
    for idx, c in enumerate(data["top3"], 1):
        if c["verdict"] == "replace_with_library":
            lib_ref = next((r["name"] for r in c.get("refs", []) if r.get("name") and _replacement_source(r)), "")
            badge = f"【可用现成库替代：{text(lib_ref)}】" if lib_ref else "【可用现成库替代】"
        else:
            badge = f"【{c['verdict_label']}】"
        gpl = " · 【许可警示：GPL/AGPL 只借思路】" if c.get("has_gpl_warning") else ""
        lines += [
            f"### {idx}. {text(c['id'])} · {text(c['title'])} {badge}{gpl}",
            "",
            f"- 优先级：影响 {level_name(c['impact'].get('level'))} · 投入 {level_name(c['effort'])} · 风险 {level_name(c['risk'])}",
            f"- **问题**：{text(c['problem'])}",
            f"- **预期收益**：{text(c['expected_gain'])}",
            f"- **代价**：{text(c['cost'])}",
        ]
        if c["refs"]:
            lines.append("- **参考来源**：" + "、".join(link(r) for r in c["refs"]))
        lines += [
            "- **下一步命令**：" + _code_line(c["next_cmd"]),
            "",
        ]
    if not data["top3"]:
        lines += ["暂无可直接推进的建议。", ""]

    adopt = [f"- {text(r['id'])} {text(r['title'])} → {link(r)}" for r in data["adopt_libraries"]]
    lines += ["## 可用现成库替代", "", *(adopt or ["暂无已核实的替代库。"]), ""]

    lines += ["## 候选总表", "", "按证据、影响、风险和投入排序。", "",
              "| 编号 | 类别 | 建议 | 影响 | 投入 | 风险 | 处理 |", "|---|---|---|---|---|---|---|"]
    details = []
    for c in data["items"]:
        decision = c["verdict_label"] + ("（未核实）" if c["status"] != "verified" else "")
        lines.append("| " + " | ".join([text(c["id"]), c["category_label"], text(c["title"]),
                     level_name(c["impact"].get("level")), level_name(c["effort"]), level_name(c["risk"]), decision]) + " |")
        details += ["", f"### {text(c['id'])} · {text(c['title'])}", "",
                    "- 位置 " + text("、".join(map(str, c["locations"])) or "待确认"),
                    "- 问题 " + text(c["problem"]), "- 预期收益 " + text(c["expected_gain"]),
                    "- 代价 " + text(c["cost"]), "- 验证 " + text(c["verify"]),
                    f"- {decision}。{text(c['reason'])}", "- 证据 " + text(str(c["evidence"] or "无")[:450])]
        if c.get("search_skipped_reason"):
            details.append("- 外部检索 " + text(c["search_skipped_reason"]))
        for ref in c["refs"]:
            details += ["", f"- {link(ref)} · {text(ref['why_relevant'])}",
                        f"  - 星标 {text(ref['stars'] if ref['stars'] is not None else '未知')} · "
                        f"更新 {text(ref['last_update'] or '未知')} · 版本 {text(ref['version'] or '未知')} · "
                        f"提交 {text(ref['pinned_sha'] or '未固定')}",
                        f"  - 许可证 {text(ref['license'] or '未知')} · {text(ref['license_risk'])}",
                        f"  - 维护 {text(ref['maintenance_risk'])}"]

    lines += ["", "<details>", f"<summary>展开详细参考卡片（共 {len(data['items'])} 项）</summary>", "",
              "## 参考卡片", *(details or ["", "暂无卡片。"]), "", "</details>"]

    profile_lines = [
        "## 项目概况", "",
        f"**{text(profile['name'])}** · {profile['files'] or 0} 个文本文件 · {profile['lines'] or 0} 行 · "
        f"{dep_count} 项依赖 · 许可 {text(profile.get('license') or '未知')}",
        "", "语言分布（行） " + ("、".join(f"{text(k)} {v['lines']}" for k, v in (profile["languages"] or {}).items()) or "未知"),
        "", "插件类型 " + text("、".join(profile["plugins"] or []) or "未识别"),
        "", "入口 " + text("、".join(profile["entries"] or []) or "未识别"),
        "", "测试命令猜测 " + text("、".join(profile["tests"] or []) or "无"),
        "", f"Git 基线 {text(git.get('head') or '无')} · 工作区 " +
        {True: "有未提交改动", False: "干净", None: "未知"}[git.get("dirty")],
    ]
    if coverage := profile.get("excerpt_coverage"):
        profile_lines.append(f"源码输入　{coverage['files']}/{coverage['total']} 个文件含正文摘录，"
                             f"另有 {coverage['indexed_only']} 个仅列路径，合计 {coverage['chars']} 字符。")
    for b in profile["baseline"]:
        profile_lines += ["", f"- {text(b['kind'])} 基线 " + ("通过" if b["ok"] else "超时" if b.get("timed_out") else "失败")
                          + f"，耗时 {b.get('seconds', '未知')} 秒"]
    comp_lines = ["", "## 同类项目", ""]
    for row in data["competitors"]:
        comp_lines.append(f"- {link(row)} · {text(row['description'])} · {text(row['difference'])}")
    if not data["competitors"]:
        comp_lines.append("没有找到已核实的同类项目。")
    lines += ["", "<details>", "<summary>展开项目概况与同类项目</summary>", "", *profile_lines, *comp_lines, "", "</details>"]

    for heading, key in (("待核实", "unverified"), ("暂不处理", "rejected")):
        lines += ["", "## " + heading, ""]
        for row in data[key]:
            detail = "、".join(row.get("issues", [])) or row.get("reason") or "待确认"
            lines.append("- " + " · ".join(text(v) for v in (row.get("id"), row.get("title"),
                         row.get("provider"), row.get("name"), detail) if v))
        if not data[key]:
            lines.append("无")
    return "\n".join(lines) + "\n"


def markdown(path, title, data):
    """阶段摘要只显示可复核的数据，原始查询留在本地 JSON 中。"""
    lines = [f"# {title}", ""]
    if "languages" in data:
        lines += [f"{text(data['name'])} · {data['files']} 个文件 · {data['lines']} 行", "",
                  "基线 " + text(data["git"].get("head") or "无提交"),
                  "", "项目许可 " + text(data.get("license") or "未知"), "", "## 语言", ""]
        lines += [f"- {text(k)}，{v['files']} 个文件，{v['lines']} 行" for k, v in data["languages"].items()]
        for key, heading in (("plugins", "插件"), ("entries", "入口"), ("tests", "可能的测试命令"),
                             ("warnings", "解析问题")):
            lines += ["", f"## {heading}", ""] + (["- " + text(x) for x in data[key]] or ["无"])
        lines += ["", "## 依赖", ""] + ([f"- {text(d['file'])} · {text(d['group'])} · {text(d['spec'])}"
                                       for d in data["dependencies"]] or ["无"])
    elif "candidates" in data:
        for c in data["candidates"] + data["feature_gaps"]:
            status = "已核实" if c["status"] == "verified" else "未核实"
            lines += [f"## {text(c['id'])} · {text(c.get('title'))}", "",
                      f"- {status} {text('、'.join(c['issues']))}", "- 位置 " + text(c.get("locations")),
                      "- 证据 " + text(c.get("evidence")), "- 验证 " + text(c.get("verify")), ""]
    elif "queries" in data:
        for row in data["queries"]:
            lines.append(f"- {text(row['target'])} · {text(row['provider'])} · {text(row['query'] or '无可用词')} · "
                         f"{text(row['status'])} {text('、'.join(row['reasons']))}")
    elif "cards" in data:
        for card in data["cards"]:
            status = "已核实" if card["status"] == "verified" else "未核实"
            lines += [f"## {text(card['id'])} · {LABELS[card['verdict']]}（{status}）", "",
                      text(card["reason"]), ""]
            lines += [f"- {link(r)} · {text(r['license_risk'])} · {text(r['maintenance_risk'])}"
                      for r in card["refs"]]
            lines.append("")
        lines += ["## 同类项目", ""] + [f"- {link(r)}" for r in data["competitors"]]
    if len(lines) == 2:
        lines.append("暂无记录。")
    path.write_text("\n".join(lines) + "\n", encoding="utf8")
