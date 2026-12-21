"""只读生成任务书。批准由本地显式操作写入独立账本。"""
import hashlib
import ntpath
import re
import shlex
import tempfile
from pathlib import Path, PurePosixPath, PureWindowsPath

from . import benchmark, differential
from .common import ID_RE, check_path, config, digest, number, read, save, write_lock
from .pipeline import Pipeline, RunOptions, now
from .privacy import redact, safe_data
from .records import extract_resume_options, optional
from .report import reference_view, text, value
from .scan import git
from .scout import has_assessment
from .winutil import fs_path

MODIFIED = "计划内容已修改，原批准已失效，请重新审批"
DRIFT = "目标项目基线已漂移，旧任务书不能直接批准。请重新定方案，若证据文件已变化请先重新侦察"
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
                        and c.get("verdict") != "no_action" and has_assessment(c)}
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
    if not from_patrol and card.get("verdict") != "no_action" and not has_assessment(card):
        raise ValueError("建议的收益或代价尚未核实，请重新评审后再定方案")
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
    if "sampling" in m and (m["sampling"] != benchmark.SAMPLING or m["direction"] != "min"
                           or m.get("json_path") != "ms" or m.get("min_delta", 0) != 0):
        raise ValueError("自动计时应以毫秒为单位，使用内置的波动门槛")
    if "comparison" in m:
        raise ValueError("原版对照不能代替指标或写入自定义 metric")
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


class CommandFormatError(ValueError):
    """只把固定的格式要求交回方案员，不转发命令正文。"""


class MeasurementConflict(ValueError):
    """方案员可以通过更换测量入口修正的冲突。"""


def _command_parts(command):
    # 保留 Windows 路径中的反斜杠，按引号外的连接符分开检查各条命令。
    lexer = shlex.shlex(command, posix=True, punctuation_chars="&|;")
    lexer.whitespace_split = True
    lexer.commenters = lexer.escape = ""
    try:
        tokens = list(lexer)
    except ValueError:
        # 不完整的引号也不能让旧批准在读取时失效。
        tokens = command.split()
    args = []
    for token in tokens:
        if re.fullmatch(r"[&|;]+", token):
            if args:
                yield args
                args = []
        else:
            args.append(token)
    if args:
        yield args


def _module_paths(module):
    path = module.replace(".", "/")
    yield path + ".py"
    yield path + "/__main__.py"
    yield path + "/__init__.py"
    for parent in PurePosixPath(path).parents:
        if parent.parts:
            yield parent.as_posix() + "/__init__.py"


def _python_entry(args):
    """返回 Python 实际运行的模块或脚本，不把内联代码和脚本参数当成入口。"""
    args = iter(args)
    for arg in args:
        if arg == "--":
            return "script", next(args, ""), []
        if not arg.startswith("-"):
            return "script", arg, []
        if arg in ("-X", "-W", "--check-hash-based-pycs"):
            next(args, None)
        elif match := re.fullmatch(r"-[bBdEhiIOPqRsSuvVx]*([cm])(.*)", arg):
            if match[1] == "c":
                break
            return "module", match[2] or next(args, ""), list(args)
    return None, "", []


def _script_configs(runner, args):
    make = runner.endswith("make")
    directory = ""
    configs = []
    args = iter(args)
    for arg in args:
        flag, _, value = arg.partition("=")
        if flag in ("--prefix", "--cwd", "-C", "--directory"):
            directory = value or next(args, "")
        elif make and flag in ("-f", "--file", "--makefile"):
            configs.append(value or next(args, ""))
        elif make and arg.startswith("-f"):
            configs.append(arg[2:])
    defaults = ("Makefile", "GNUmakefile") if make else ("package.json",)
    for name in configs or defaults:
        if name:
            yield ntpath.join(directory, name)


def _entries(args, depth=0):
    """逐个给出可能的入口和它是否也可能是测试发现目录。只作静态检查。"""
    if not args or depth > 6:
        return
    runner = ntpath.basename(args[0]).lower().removesuffix(".exe").removesuffix(".cmd")
    rest = args[1:]
    if runner in ("env", "npx") or re.match(r"^[A-Za-z_][A-Za-z_0-9]*=", args[0]):
        while rest and rest[0].startswith("-"):
            rest = rest[1:]
        yield from _entries(rest, depth + 1)
        return
    if runner in ("uv", "poetry") and rest and rest[0] == "run":
        yield from _entries(rest[1:], depth + 1)
        return
    if re.fullmatch(r"(?:pythonw?|py|pypy)(?:\d+(?:\.\d+)*)?", runner):
        mode, entry, rest = _python_entry(rest)
        if not entry:
            return
        if mode == "script":
            yield entry, False
            return
        for path in _module_paths(entry):
            yield path, False
        runner = entry.lower()
        if runner not in ("pytest", "unittest"):
            return
    elif runner in ("cmd", "bash", "sh", "pwsh", "powershell") and depth < 2:
        for i, arg in enumerate(rest):
            if arg.lower() in ("/c", "-c", "-command") and rest[i + 1:]:
                nested = rest[i + 1:]
                if len(nested) == 1:
                    for part in _command_parts(nested[0]):
                        yield from _entries(part, depth + 1)
                else:
                    yield from _entries(nested, depth + 1)
                break
    elif runner in ("npm", "pnpm", "yarn", "make", "gmake", "nmake"):
        for path in _script_configs(runner, rest):
            yield path, False
        # 脚本名和 make 目标不是路径，另查显式传给脚本的参数。
        if "--" not in rest:
            return
        rest = rest[rest.index("--") + 1:]
    else:
        yield args[0], False

    tests = runner in ("pytest", "py.test", "unittest")
    for arg in rest:
        if arg.startswith("-"):
            if "=" not in arg:
                continue
            arg = arg.partition("=")[2]
        target = arg.partition("::")[0]
        if not target:
            continue
        yield target, tests
        if tests and not target.endswith(".py") and all(s.isidentifier() for s in target.split(".")):
            # unittest 允许包.模块.测试类.方法，模块可以在任一层结束。
            parts = target.split(".")
            for end in range(1, len(parts) + 1):
                yield "/".join(parts[:end]) + ".py", False
    # 测试运行器会自己去找命令里没写出的文件：conftest.py 一律加载，没给路径时还会自动发现测试文件。
    if runner in ("pytest", "py.test"):
        yield _CONFTEST, False
        if not any(re.search(r"[\\/]|::|\.py$", arg, re.I) for arg in rest if not arg.startswith("-")):
            yield _DISCOVERED, False
    elif runner == "unittest":
        positional, items = [], iter(rest)
        for arg in items:
            if arg in _UNITTEST_VALUED:
                next(items, None)
            elif not arg.startswith("-"):
                positional.append(arg)
        if positional in ([], ["discover"]) and not any(
                a in ("-s", "--start-directory") or a.startswith("--start-directory=") for a in rest):
            yield _DISCOVERED, False


_CONFTEST = re.compile(r"conftest\.py", re.I)
_DISCOVERED = re.compile(r"test[^\\/]*\.py|[^\\/]*_test\.py", re.I)
_UNITTEST_VALUED = {"-k", "-s", "-p", "-t", "--start-directory", "--pattern", "--top-level-directory"}


def measurement_issues(doc, root=None):
    scope = sorted({PureWindowsPath(name) for key in ("allowed_scope", "files", "allow_delete")
                    for name in doc.get(key, [])})
    additional = []
    if root is not None:
        # A writable directory can also receive a *new* test hook after approval.
        for name in doc.get("allowed_scope", []):
            if _path(root, name).is_dir() or name.endswith(("/", "\\")):
                additional.extend(PureWindowsPath(name) / leaf for leaf in ("conftest.py", "test_optiscout.py"))
    seen = set()
    for kind, command in plan_commands(doc):
        for args in _command_parts(command):
            for value, directory in _entries(args):
                auto = isinstance(value, re.Pattern)
                if auto:
                    # 命令里没写出这个文件，按文件名在范围里找测试运行器会自动加载的那些。
                    candidates = scope if kind == "验证" else scope + additional
                    hit = next((item for item in candidates if value.fullmatch(item.name)), None)
                else:
                    path = PureWindowsPath(ntpath.normpath(value))
                    if path.anchor or ".." in path.parts:
                        continue
                    if any(path.is_relative_to(item) for item in scope):
                        hit = path
                    elif directory:
                        hit = next((item for item in scope if item.is_relative_to(path)), None)
                    else:
                        hit = None
                if hit is None or (kind, hit) in seen:
                    continue
                seen.add((kind, hit))
                name = hit.as_posix() + ("（测试运行器会自动加载它）" if auto else "")
                if kind == "验证":
                    yield kind, f"注意：验证命令运行了执行者可以修改的 {name}，执行者可能削弱测试，请审查测试改动。"
                else:
                    yield kind, (f"{kind}命令依赖执行者可以修改的文件 {name}，执行者能改评分。"
                                 "请把测量写成内联命令（python -c），或使用范围外、基线里已存在的脚本"
                                 + ("；测试运行器要显式写出范围外的测试路径。" if auto else "。"))


def _validate(obj, root, *, check_measurements=True):
    if "comparison" in obj:
        differential.validate(obj["comparison"])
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
        if (isinstance(cmd, str) and re.search(r"[\r\n\t]", cmd) and redact(cmd) == cmd
                and "[疑似密钥:" not in cmd):
            raise CommandFormatError(f"{kind}命令须为单行文本，不能含换行或制表符。请用单行断言或已有测试")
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
    if check_measurements:
        warnings = []
        for kind, message in measurement_issues(obj, root):
            if kind != "验证":
                raise MeasurementConflict(message)
            warnings.append(message)
        return warnings


def _check_evidence(folder, root, candidate):
    """证据来自上次扫描。仅核对引用文件，允许无关提交后另建计划。"""
    locations = candidate.get("locations", [])
    if not locations:
        return
    hashes = read(folder / "profile.json").get("file_hashes", {})
    for name in {loc.rpartition(":")[0] for loc in locations}:
        path = _path(root, name)
        if path.is_file() and hashes.get(name):
            with path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() == hashes[name]:
                    continue
        raise ValueError(f"证据文件 {name} 已变化或无法核实，请重新侦察后再定方案")


def _baseline(root, obj):
    if not root.is_dir():
        raise ValueError(DRIFT)
    hashes = {}
    sources = obj.get("example_sources", {})
    if not isinstance(sources, dict):
        raise ValueError("测试样例来源格式错误")
    for name in dict.fromkeys([*obj["files"], *sources]):
        path = _path(root, name)
        if path.is_file():
            with path.open("rb") as stream:
                hashes[name] = hashlib.file_digest(stream, "sha256").hexdigest()
        else:
            hashes[name] = None
        if name in sources and hashes[name] != sources[name]:
            raise ValueError(f"测试文件 {name} 已变化，请重新侦察后再定方案")
    return dict(baseline_head=git(root, "rev-parse", "HEAD") or None,
                baseline_files_digest=digest([str(root), hashes]))


def _check_baseline(root, doc, md):
    if any(doc.get(k) != v for k, v in _baseline(root, doc).items()):
        raise ValueError(DRIFT)
    # 旧版重批时可能只刷新 JSON，正文仍指向另一份代码。
    lines = md.read_text(encoding="utf-8").splitlines()
    spec = doc.get("comparison")
    markers = [line for line in lines if line.startswith("- 原版对照清单 ")]
    if markers != (["- 原版对照清单 " + digest(spec)] if spec else []):
        raise ValueError("原版对照清单与任务书不一致，请重新定方案")
    if ("- HEAD " + (doc["baseline_head"] or "无") not in lines
            or "- 文件摘要 " + doc["baseline_files_digest"] not in lines):
        raise ValueError("任务书与记录中的项目基线不一致，请重新定方案")


def _digest(doc, md):
    core = {k: v for k, v in doc.items() if k not in
            ("status", "approval", "stale_reason", "content_digest", "effective_status")}
    return digest([core, hashlib.sha256(md.read_bytes()).hexdigest()])


def _warning_lines(doc):
    return ["- " + text(warning) for warning in doc.get("warnings", [])]


def _approval_warnings(doc, md, warnings):
    # 补齐旧任务书或人工编辑后缺少的告警，保留原文，避免原地写入链接目标。
    doc.pop("warnings", None)
    if not warnings:
        return
    doc["warnings"] = warnings
    body = md.read_bytes()
    lines = set(body.splitlines())
    missing = [line for line in _warning_lines(doc) if line.encode("utf8") not in lines]
    if missing:
        with tempfile.NamedTemporaryFile(dir=md.parent, delete_on_close=False) as tmp:
            tmp.write(body + ("\n" + "\n".join(missing) + "\n").encode("utf8"))
            tmp.close()
            Path(tmp.name).replace(md)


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
    if doc.get("measurement_note"):
        lines.extend(["", "## 测量与行为核对", "", text(doc["measurement_note"])])
    if doc.get("example_sources"):
        section("样例来源（只读，不扩大修改范围）", doc["example_sources"])
    if m := doc.get("metric"):
        lines.extend(["", "## 实验指标", ""])
        m_note = notes.get("metric").strip() if isinstance(notes.get("metric"), str) else ""
        cmd_block("指标命令", m["command"], m_note)
        lines.append("- 提取规则　" + text(str(m.get("regex", m.get("json_path")))))
        if m.get("sampling") == benchmark.SAMPLING:
            lines.append("- 毫秒，越小越好。最低改善为上次最佳值的 5% 与两组较大中位绝对偏差的 3 倍中的较大值。")
        else:
            lines.append(f"- 方向 {m['direction']}，最小改善 {m.get('min_delta', 0)}")
        g_notes = notes.get("guards") if isinstance(notes.get("guards"), list) else []
        for idx, g in enumerate(m.get("guards", [])):
            g_note = g_notes[idx].strip() if idx < len(g_notes) and isinstance(g_notes[idx], str) else ""
            cmd_block("Guard", g, g_note)
    if comparison := doc.get("comparison"):
        lines.extend(["", "## 原版对照", "", text(differential.note(comparison)),
                      "- 批准后用独立解释器调用工作树中的函数。请确认额外输入不会产生副作用。",
                      "- 原版对照清单 " + digest(comparison),
                      "- 对照输入指纹 " + comparison["inputs_sha256"],
                      "- 内置检查程序指纹 " + comparison["worker_sha256"]])
    lines.extend(["", "## 9. 验证与人工验收", ""])
    lines.extend(_warning_lines(doc))
    v_notes = notes.get("verify_commands") if isinstance(notes.get("verify_commands"), list) else []
    for idx, cmd in enumerate(doc["verify_commands"]):
        v_note = v_notes[idx].strip() if idx < len(v_notes) and isinstance(v_notes[idx], str) else ""
        cmd_block("验证命令", cmd, v_note)
    lines.extend("- 人工 " + text(s) for s in doc["manual_acceptance"])
    section("10. STOP 条件与项目基线", [*doc["stop_conditions"], "HEAD " + (doc["baseline_head"] or "无"),
                                           "文件摘要 " + doc["baseline_files_digest"]])
    return "\n".join(lines) + "\n"


def _local_examples(spec, targets, root, folder):
    hashes = read(folder / "profile.json").get("file_hashes", {}) if folder else {}
    return benchmark.project_cases(spec, targets, root, _path, hashes)


def _standalone_comparison(spec, targets, root, folder, limit):
    """未自动计时时，只有方案明确指定纯函数和种子才能启用对照。"""
    if not targets or not isinstance(spec, dict) or set(spec) != {"module", "function", "inputs"}:
        raise ValueError("python_compare 需要可对照的目标、module、function 和 inputs")
    module, fn, seeds = spec["module"], spec["function"], spec["inputs"]
    target = targets.get(f"{module}.{fn}")
    if (not target or not isinstance(seeds, list) or not 2 <= len(seeds) <= 6
            or any(not isinstance(s, list) or not target["min_args"] <= len(s) <= target["max_args"]
                   for s in seeds)):
        raise ValueError("原版对照需要证据所在的顶层纯函数和 2 至 6 组参数匹配的输入")
    unique = {repr(args): args for args in seeds}
    if len(unique) != len(seeds):
        raise ValueError("原版对照需要 2 至 6 组不同的输入")
    if limit == 0:
        return None, {}
    # 只补充已有断言的输入，答案始终来自获批基线。审批前不导入项目。
    checks, sources = _local_examples(spec, targets, root, folder)
    for case in [*target.get("examples", []), *checks]:
        args = case["args"]
        if target["min_args"] <= len(args) <= target["max_args"]:
            unique.setdefault(repr(args), args)
    return differential.build(module, fn, list(unique.values()), limit), sources


def _planner_doc(result, root, *, timing_targets=None, comparison_targets=None, folder=None,
                 comparison_limit=differential.DEFAULT_LIMIT):
    if not result:
        raise ValueError("方案员未启用或没有返回计划，请检查离线配置")
    doc = safe_data({k: result.get(k) for k in (*TEXT, *LISTS)})
    for key in ("metric", "allow_delete", "command_notes"):
        if result.get(key) is not None:
            doc[key] = safe_data(result[key])
    if isinstance(doc.get("metric"), dict) and "sampling" in doc["metric"]:
        raise ValueError("sampling 由工具生成，请通过 python_benchmark 提供计时样例")
    if "comparison" in result or (isinstance(doc.get("metric"), dict) and "comparison" in doc["metric"]):
        raise ValueError("comparison 由工具生成，不能从方案员答卷直接指定")
    reason = result.get("comparison_reason")
    if reason is not None and not isinstance(reason, str):
        raise ValueError("comparison_reason 应为不适合原版对照的文字说明")
    comparison_reason = " ".join(redact(reason).split())[:180] if isinstance(reason, str) else ""
    if comparison_reason and (result.get("python_compare") is not None or result.get("python_benchmark") is not None):
        raise ValueError("已说明不适合原版对照，comparison_reason 不能与自动对照或自动计时同时提供")
    if result.get("python_compare") is not None:
        if result.get("python_benchmark") is not None:
            raise ValueError("请勿同时给 python_compare 和 python_benchmark")
        comparison, sources = _standalone_comparison(result["python_compare"], comparison_targets,
                                                     root, folder, comparison_limit)
        if comparison:
            doc["comparison"] = comparison
        if sources:
            doc["example_sources"] = sources
    if "metric" not in doc and timing_targets is not None and result.get("python_compare") is None:
        generated = None
        if result.get("python_benchmark") is not None:
            spec = result["python_benchmark"]
            checks, sources = _local_examples(spec, timing_targets, root, folder)
            generated = benchmark.generate(spec, timing_targets, test_cases=checks, comparison_limit=comparison_limit)
            if sources:
                doc["example_sources"] = sources
        elif not result.get("measurement_reason") and not comparison_reason:
            generated = benchmark.from_documentation(timing_targets, comparison_limit=comparison_limit)
        if generated:
            metric, note = generated
            if comparison := metric.pop("comparison", None):
                doc["comparison"] = comparison
            doc["metric"] = metric
            if not isinstance(doc.get("command_notes", {}), dict):
                raise ValueError("command_notes 必须是对象")
            doc.setdefault("command_notes", {})["metric"] = note
        else:
            doc["measurement_note"] = "未设置性能指标。只能检查功能，不能据此认定速度提升。"
            reason = result.get("measurement_reason")
            if isinstance(reason, str) and reason.strip():
                doc["measurement_note"] += " " + redact(reason).strip()[:180]
    if "metric" not in doc and "comparison" in doc:
        doc["measurement_note"] = "只核对原版与改版的行为，未设置性能指标，不能据此认定提速。"
    auto_timing = isinstance(doc.get("metric"), dict) and doc["metric"].get("sampling") == benchmark.SAMPLING
    if comparison_targets and "comparison" not in doc and not auto_timing:
        if comparison_limit:
            why = comparison_reason or "方案没有提供原版对照输入"
            notice = f"未做原版对照。{why.rstrip('。')}。批准前请确认独立测试覆盖改动前后的行为。"
        else:
            notice = "原版对照已在配置中关闭。"
        doc["measurement_note"] = " ".join(filter(None, (doc.get("measurement_note"), notice)))
    if isinstance(doc["manual_acceptance"], str):
        doc["manual_acceptance"] = [doc["manual_acceptance"]] if doc["manual_acceptance"].strip() else []
    if warnings := _validate(doc, root):
        doc["warnings"] = warnings
    return doc


def plan(run_dir, *, only=None, from_patrol=None, cfg=None, offline=False, dry_run=False, on_event=None):
    folder = _folder(run_dir)
    state = _state(folder)
    saved = extract_resume_options(state, folder=folder)
    cfg = cfg if cfg is not None else config(saved["config"])
    candidate, card, change, refs = _source(folder, state, only, from_patrol)
    _check_evidence(folder, check_path(Path(state["target"]).resolve()), candidate)
    dry_run = dry_run or saved["dry_run"]
    opts = RunOptions(command="plan", target=str(folder), on_event=on_event, dry_run=dry_run,
                      offline=offline or saved["offline"] or bool(state.get("simulated")))
    pipeline = Pipeline(opts, cfg)
    pipeline.state["current_stage"] = "plan"
    data = safe_data(dict(candidate=candidate, card=card, change=change, refs=refs))
    profile_data = optional(folder / "profile.json") or {}
    if profile_data.get("goal") == "speed":
        data["baseline"] = profile_data.get("baseline", [])
    timing_targets = comparison_targets = None
    comparison_limit = cfg["improve"].get("comparison_cases", differential.DEFAULT_LIMIT)
    if candidate.get("category") in ("performance", "reinvented_wheel"):
        comparison_targets = benchmark.targets(candidate, pipeline.root, _path)
        if candidate["category"] == "performance":
            timing_targets = comparison_targets
        key = "timing_targets" if timing_targets is not None else "comparison_targets"
        data[key] = {name: {k: v for k, v in target.items() if k != "examples"}
                     for name, target in comparison_targets.items()}
        if comparison_targets:
            data["comparison_cases"] = comparison_limit
    try:
        for attempt in range(2):
            result = pipeline.model("planner", data)
            if dry_run:
                return dict(dry_run=True, run_dir=str(folder), message="已写入提示词，未生成可审批计划")
            try:
                doc = _planner_doc(result, pipeline.root, timing_targets=timing_targets,
                                   comparison_targets=comparison_targets, folder=folder,
                                   comparison_limit=comparison_limit)
                break
            except (MeasurementConflict, CommandFormatError) as exc:
                if isinstance(exc, CommandFormatError) and not cfg["json_repair_retry"]:
                    raise
                if attempt:
                    source = f"--from-patrol {from_patrol}" if from_patrol else f"--only {candidate['id']}"
                    raise ValueError(f'{exc} 已重写一次，仍未通过。请重试 optiscout plan "{folder}" {source}') from exc
                data = dict(data, validation_error=redact(exc))
    except (Exception, KeyboardInterrupt):
        if pipeline.state.get("tamper_warning"):
            pipeline.state.update(status="failed", finished=now())
            pipeline.store()
        raise
    conclusions = list(dict.fromkeys(r["license_risk"] for r in refs))
    if any(r["license_level"] == "danger" for r in refs):
        rule = "GPL/AGPL 只借思路，禁止照抄"
        conclusions.append(rule)
        doc["prohibitions"].append(rule)
    with write_lock(folder):
        latest = _state(folder)
        if _source(folder, latest, only, from_patrol) != (candidate, card, change, refs):
            raise ValueError("方案生成期间来源发生变化，请重新核实")
        if Path(latest["target"]).resolve() != pipeline.root:
            raise ValueError(DRIFT)
        _check_evidence(folder, pipeline.root, candidate)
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
            # 重复批准仍有效的旧计划时，不给旧指纹补字段，也不签发新的批准。
            legacy = (doc.get("status") == "approved" and "warnings" not in doc
                      and _effective(folder, doc, md)[0] == "approved" and any(measurement_issues(doc)))
            warnings = _validate(doc, root, check_measurements=not legacy)
            candidate, _, _, refs = _source(folder, state, None if doc["patrol_change_id"] else doc["candidate_id"],
                                            doc["patrol_change_id"])
            if doc["refs"] != refs:
                raise ValueError("参考已变化，请重新生成计划")
            if spec := doc.get("comparison"):
                target = f"{spec['module']}.{spec['function']}"
                if (candidate.get("category") not in ("performance", "reinvented_wheel")
                        or target not in benchmark.targets(candidate, root, _path)):
                    raise ValueError("原版对照目标与性能证据不符，请重新定方案")
            if any(r["license_level"] == "danger" for r in refs) and not all(
                    "只借思路，禁止照抄" in value for value in (doc["license_conclusion"], " ".join(doc["prohibitions"]))):
                raise ValueError("缺少 GPL/AGPL 禁止照抄红线")
            if not md.is_file():
                raise ValueError("计划任务书已缺失，无法批准")
            _check_baseline(root, doc, md)
            _check_evidence(folder, root, candidate)
            if legacy:
                return doc
            _approval_warnings(doc, md, warnings)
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
    _validate(doc, root, check_measurements=False)
    if approval and any(approval.get(k) != doc.get(k) for k in ("baseline_head", "baseline_files_digest")):
        return "stale", DRIFT
    try:
        _check_baseline(root, doc, md)
        _check_evidence(folder, root, doc)
    except (OSError, ValueError) as exc:
        return "stale", redact(exc)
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
