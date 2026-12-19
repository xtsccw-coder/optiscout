"""改进断点和给人看的证据共用一份数据。"""
import json

from .differential import coverage_note
from .common import save
from .pipeline import now
from .privacy import safe_data
from .records import event_rows, improvement_commands, optional
from .report import SEVERITY, VERDICT, attach_improvements, text


def plain(path):
    if path.is_symlink() or path.is_junction() or (path.is_file() and path.stat().st_nlink > 1):
        raise ValueError("记录路径被链接替换，请检查现场")
    return path


def directory(folder, pid):
    if plain(folder).resolve() != folder:
        raise ValueError("运行目录被替换，请检查现场")
    return plain(plain(folder / "improve") / pid)


def markdown(s):
    scope = s.get("scope", {})
    lines = ["# 改进证据 " + s["plan_id"], "", text(s["summary"]), "", "## 改了什么", ""]
    for name, kind in scope.get("files", {}).items():
        lines.append("- " + {"A": "新增", "M": "修改", "D": "删除"}[kind] + " " + text(name))
    lines += ["", "范围检查　" + ("通过" if scope.get("ok") else text(scope.get("reason", "待检查"))),
              "", "最终验证　" + text(s["verification"]), "", "## 交叉审查", ""]
    for review in s["reviews"]:
        lines.append("- " + VERDICT[review["verdict"]])
        lines.extend("  - " + text(SEVERITY[i["severity"]]) + "　" + text(i["message"]) for i in review["issues"])
    for key, label in (("warnings", "告警"), ("manual_acceptance", "人工验收")):
        if s[key]:
            lines += ["", "## " + label, ""] + ["- " + text(v) for v in s[key]]
    for key in ("resume_cmd", "adopt_cmd", "discard_cmd"):
        if s.get(key):
            lines += ["", "    " + s[key]]
    lines += ["", "## 各轮取舍", ""]
    for row in s["rounds"]:
        decision = "保留" if row["kept"] else "未保留"
        lines.append(f"- 第 {row['round']} 轮　{decision}　{text(row['reason'])}")
        if info := row.get("comparison"):
            status = {"baseline": "记录原版", "matched": "与原版一致", "different": "发现差异",
                      "unstable": "无法稳定复现", "invalid": "检查失败"}.get(info.get("status"), "待核实")
            lines.append(f"  - 原版对照　{status}，共 {info['count']} 组，耗时 {info['seconds']} 秒")
            if info.get("exceptions"):
                lines.append(f"  - 其中 {info['exceptions']} 组抛出异常，只比较异常类型")
            if coverage := coverage_note(info):
                lines.append("  - " + text(coverage))
            if info.get("inputs_sha256"):
                lines.append("  - 输入指纹　" + text(info["inputs_sha256"]))
        for key, label in (("attempt", "尝试"), ("metric", "指标"), ("commit", "提交"),
                           ("mad_ms", "耗时中位绝对偏差（毫秒）"), ("required_delta_ms", "最低改善（毫秒）"),
                           ("pivot_applied", "换思路"), ("pivot", "触发换思路"), ("fork", "换思路（旧版）"),
                           ("early_stop", "提前结束"), ("rejected_tree", "被拒绝的树")):
            val = row.get(key)
            if val is not None and val != "":
                if key == "pivot_applied":
                    if val is not True:
                        continue
                    val = "本轮按提示换了新思路"
                elif key == "pivot" and val is True:
                    val = "已提示下一轮换思路"
                elif key == "fork" and val is True:
                    val = "已切换分支"
                lines.append(f"  - {label}　{text(val)}")
    if s.get("early_stop_reason") and not any(row.get("early_stop") for row in s["rounds"]):
        lines.append(f"- 提前结束　{text(s['early_stop_reason'])}")
    lines += ["", "## 验证和测量", ""]
    for c in s["checks"]:
        outcome = "超时" if c["timed_out"] else "通过" if c["ok"] else "失败"
        lines += [f"- {c['kind']}　{outcome}　{c['seconds']} 秒　{text(c['output'])}",
                  "", "      " + c["command"], "", "  " + text(c["summary"] or "无输出")]
    lines += ["", "## 基线和调用记录", ""]
    cleaned = bool(s.get("worktree_cleaned")) or s.get("status") == "discarded"
    meta = [("content_digest", "计划指纹"), ("baseline_head", "基线")]
    if s.get("adopted_branch"):
        meta.append(("adopted_branch", "采纳分支"))
    if not cleaned:
        meta += [("branch", "分支"), ("worktree", "工作树")]
    meta += [("final_commit", "当前提交"), ("diff_sha256", "差异指纹")]
    for key, label in meta:
        lines.append(f"- {label}　{text(s.get(key))}")
    if squashed := s.get("squashed"):
        lines.append(f"- 单提交整理　由 {text(str(squashed.get('source', ''))[:12])} 整理而来，"
                     f"树对象 {text(str(squashed.get('tree', ''))[:12])} 不变；"
                     "指标和 Guard 在整理前测得，结果同样适用于当前提交")
    if cleaned:
        lines.append("- 工作树状态　已清理")
    lines.append(f"- 共 {len(s['calls'])} 次调用，输入 {s['budget']['input_chars_used']} 字符，累计用时 {s['elapsed_seconds']} 秒")
    for call in s["calls"]:
        lines.append(f"- {text(call['role'])}　{text(call['backend'])}　{call.get('seconds', '待确认')} 秒")
    return "\n".join(lines) + "\n"


def publish(folder, s, event, on_event=None):
    pid = s["plan_id"]
    path = directory(folder, pid)
    s.update(updated=now(), **improvement_commands(folder, s))
    save(plain(path / "evidence.json"), **s)
    plain(path / "evidence.md").write_text(markdown(s), encoding="utf8")
    if s["status"] != "running" and not s.get("tamper_warning"):
        report = optional(plain(folder / "report.json"))
        if report and isinstance(report.get("markdown"), str):
            attach_improvements(report, folder)
            save(folder / "report.json", **report)
            plain(folder / "report.md").write_text(report["markdown"], encoding="utf8")
    events = plain(folder / "events.jsonl")
    seq = max((e["seq"] for e in event_rows(folder)), default=0) + 1
    current = s["rounds"][-1]["round"] if s["rounds"] else 0
    if event == "model_start":
        current = s["calls"][-1]["round"]
    elif s.get("pending"):
        current = s["pending"]["round"]
    data = dict(plan_id=pid, phase=s["phase"], status=s["status"],
                role=s["calls"][-1]["role"] if event == "model_start" else None)
    attempt = None
    if event == "round_done" and s["rounds"]:
        attempt = s["rounds"][-1].get("attempt")
    elif event == "round_committed" and not s.get("pending") and s["rounds"]:
        attempt = s["rounds"][-1].get("attempt")
    if isinstance(attempt, str) and attempt.strip():
        data["attempt"] = attempt if len(attempt) <= 60 else attempt[:59].rstrip() + "…"
    row = safe_data(dict(ts=now(), seq=seq, event=event, stage="improve", message=s["summary"],
                         current=current, total=s["max_rounds"], data=data))
    with events.open("a+b") as stream:
        if stream.tell():
            stream.seek(-1, 2)
            if stream.read(1) != b"\n":
                stream.write(b"\n")
        stream.write((json.dumps(row, ensure_ascii=False) + "\n").encode("utf8"))
    if on_event:
        try:
            on_event(row)
        except Exception:
            pass


def result(s):
    return dict(summary=s["summary"], changed_files=list(s.get("scope", {}).get("files", {})),
                verification=s["verification"], review=s["review"], adopt_cmd=s["adopt_cmd"],
                **{k: v for k, v in s.items() if k not in
                   ("summary", "verification", "review", "adopt_cmd")})
