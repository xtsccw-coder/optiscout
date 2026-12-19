"""为获批的 Python 纯函数生成可重放的边界输入，并核对独立进程的观察结果。"""
import hashlib
from itertools import zip_longest
import json
import keyword
from pathlib import Path
import re
import sys
import time

from .common import digest
from .privacy import detect_secret
from .winutil import run_process


VERSION = "python_boundary_v3"
DEFAULT_LIMIT = 256
MAX_LIMIT = 512
_INPUT_BUDGET = 256_000  # 紧凑 ASCII JSON 的总字节数，不含外层信封
_LENGTH_BUDGET = 96_000
_LENGTHS = (4096, 2048, 1024, 1000, 512, 256, 128, 64, 32, 16, 8)
_MAX_NUMBER = 10**15
_WORKER = Path(__file__).with_name("_compare_worker.py")
_TYPES = {"NoneType", "bool", "int", "float", "str", "list", "tuple", "dict", "exception"}


def _variants(value):
    """整数附近与常见小规模边界，列表保留相对顺序，文本仅取原有字符或空串。"""
    if type(value) is bool:
        yield not value
    elif type(value) in (int, float):
        cast = type(value)
        for x in (value - 1, value + 1, 0, 1, -1, *range(2, 17), -2, 31, 32, 33, 63, 64):
            if abs(x) <= _MAX_NUMBER:
                yield cast(x)
        if cast is float:
            yield value / 2
    elif isinstance(value, (str, list)) and value:
        for n in (0, 1, 2, 3, 4, 8, 16, 32, 64, 128, 256):
            yield value[:n]
            if n:
                yield value[-n:]
                yield value[:1] * n
                yield value[-1:] * n
        # 常见分块、扩容阈值的两侧。放在固定长度后，防止挤掉其他参数的边界。
        for size in (8, 16, 32, 64, 128, 256):
            for n in (size - 1, size + 1):
                yield value[:1] * n
                yield value[-1:] * n
        yield value[:-1]
        yield value[1:]
        yield value[::2]
        mid = len(value) // 2
        yield value[:mid] + value[mid:mid+1] + value[mid:]
        if isinstance(value, list) and all(type(x) is int for x in value):
            # 扩展单调列表时保留排序方向。平坦列表按升序生成。
            asc = all(a <= b for a, b in zip(value, value[1:]))
            desc = all(a >= b for a, b in zip(value, value[1:]))
            if asc or desc:
                for n in (3, 8, 16):
                    for step in (1, 2):
                        yield sorted((i // step for i in range(n)), reverse=not asc)
            # 替换列表中的一个值，覆盖负数、零以及恰好相等的相邻项。
            for i in dict.fromkeys([0, len(value)//2, len(value)-1]):
                for x in (0, -1, 1, value[i] - 1, value[i] + 1, value[i-1]):
                    if abs(x) <= _MAX_NUMBER:
                        v = [*value[:i], x, *value[i+1:]]
                        yield sorted(v, reverse=not asc) if asc or desc else v


def _boundaries(args):
    """阈值、下标和长度等参数还需覆盖集合本身的边界，不能只试固定的小数字。"""
    for pos, scalar in enumerate(args):
        if type(scalar) not in (int, float):
            continue
        cast = type(scalar)
        for seq in args:
            if not isinstance(seq, (list, str)) or not seq:
                continue
            pivots = [len(seq)]
            if isinstance(seq, list) and all(type(x) is cast for x in seq):
                pivots = list(dict.fromkeys([seq[0], seq[-1], seq[len(seq)//2], len(seq), *seq[:8]]))
            for step in (0, -1, 1):
                for pivot in pivots:
                    if abs(pivot + step) <= _MAX_NUMBER:
                        yield [*args[:pos], cast(pivot + step), *args[pos+1:]]


def _around(args):
    pools = []
    for arg in args:
        unique = {repr(arg): arg}
        for v in _variants(arg):
            unique.setdefault(repr(v), v)
        pools.append(list(unique.values()))
    # 先逐个改参数，再组合改变。轮流取各组种子，避免一组耗尽预算。
    edges = _boundaries(args)
    for i in range(1, max(map(len, pools), default=0)):
        if probe := next(edges, None):
            yield probe
        for pos, pool in enumerate(pools):
            if i < len(pool):
                yield [*args[:pos], pool[i], *args[pos+1:]]
        if len(pools) > 1:
            yield [p[i % len(p)] for p in pools]
    yield from edges
    if len(pools) > 1:
        for i in range(64):
            yield [p[(i * (2 * j + 1) + j) % len(p)] for j, p in enumerate(pools)]


def _flat(value):
    return isinstance(value, str) or isinstance(value, list) and not any(isinstance(x, list) for x in value)


def _expand(value, size):
    if isinstance(value, str):
        return (value * (1 + size // len(value)))[:size]
    return [value[i * len(value) // size] for i in range(size)]


def _linked_columns(seeds):
    """在相同参数个数的样例中寻找等长列。至少两种不同长度都吻合，才联动整数。"""
    by_arity = {}
    for args in seeds:
        by_arity.setdefault(len(args), []).append(args)
    for rows in by_arity.values():
        sequences, numbers = {}, {}
        for pos, column in enumerate(zip(*rows)):
            if all(_flat(v) for v in column):
                sequences.setdefault(tuple(map(len, column)), []).append(pos)
            elif all(type(v) is int for v in column):
                numbers.setdefault(column, []).append(pos)
        for lengths, positions in sequences.items():
            counts = numbers.get(lengths, ()) if len(set(lengths)) > 1 else ()
            if len(positions) > 1 or counts:
                available = [args for args, n in zip(rows, lengths) if n]
                if available:
                    yield positions, counts, available


def _length_cases(seeds):
    """优先覆盖不同规模，再轮换种子补两侧，避免多个相似样例耗尽长输入预算。"""
    linked = list(_linked_columns(seeds))
    if linked:
        # 先抽查大输入与常见的千项分界，再补分块处的两侧。每个长度只取一组种子。
        large = (4096, 1000, 1001, 2048, 1024, 999, 512, 2049, 2047, 4097, 1025, 1023, 513, 511, 4095)
        small = (n for size in _LENGTHS if size < 512 for n in (size, size - 1, size + 1))
        for i, n in enumerate((*large, *small)):
            for positions, counts, group in linked:
                seed = group[i % len(group)]
                args = seed.copy()
                for pos in positions:
                    args[pos] = _expand(args[pos], n)
                for pos in counts:
                    args[pos] = n
                yield args
                # 长度关系只是推测。保留长序列配原参数，防止漏掉不等长时的行为。
                if n == 1001:
                    for pos in positions:
                        yield [*seed[:pos], args[pos], *seed[pos+1:]]

    # 剩余预算轮流扩展各位置的单个参数。
    groups = {}
    for args in seeds:
        for pos, value in enumerate(args):
            if value and _flat(value):
                groups.setdefault((pos, type(value)), []).append(args)
    index = 0
    for size in _LENGTHS:
        for n in (size, size - 1, size + 1):
            for (pos, _), group in groups.items():
                args = group[index % len(group)]
                yield [*args[:pos], _expand(args[pos], n), *args[pos+1:]]
            index += 1


def inputs(seeds, limit):
    """先保留原样例，再给常见长度留最多八分之一名额，余量用于数值和组合。"""
    if limit <= 0:
        return []
    result, seen = [], set()
    remaining = _INPUT_BUDGET

    def add(args, ceiling):
        nonlocal remaining
        key = json.dumps(args, separators=(",", ":"), allow_nan=False)
        if key in seen or len(key) > min(ceiling, remaining):
            return
        seen.add(key)
        remaining -= len(key)
        result.append(args)

    for args in seeds:
        add(args, 8192)
        if len(result) == limit:
            return result
    target = min(limit, len(result) + limit // 8)
    reserved = remaining - _LENGTH_BUDGET
    if len(result) < target:
        for args in _length_cases(seeds):
            add(args, min(24_576, remaining - reserved))
            if len(result) == target:
                break
    if len(result) < limit:
        for batch in zip_longest(*(_around(args) for args in seeds)):
            for args in batch:
                if args is not None:
                    add(args, 4096)
                    if len(result) == limit:
                        return result
    return result


def _source():
    return _WORKER.read_text(encoding="utf8")


def _max_lengths(cases):
    sizes = {}
    for args in cases:
        for value in args:
            if isinstance(value, (str, list)):
                key = type(value).__name__
                sizes[key] = max(sizes.get(key, 0), len(value))
    return sizes


def _safe_seed(value, depth=0):
    if value is None or type(value) is bool:
        return True
    if type(value) in (int, float):
        return abs(value) <= _MAX_NUMBER
    if isinstance(value, str):
        return bool(re.fullmatch(r"[\w .,:\-]{0,256}", value)) and not detect_secret(value)
    return (isinstance(value, list) and depth < 5 and len(value) <= 256
            and all(_safe_seed(v, depth+1) for v in value))


def build(module, function, seeds, limit=DEFAULT_LIMIT):
    """只把少量种子和指纹存入计划。输入由本地代码生成，不接受可执行表达式。"""
    if type(limit) is not int or not 0 <= limit <= MAX_LIMIT:
        raise ValueError(f"原版对照上限应为 0 至 {MAX_LIMIT} 的整数")
    if not limit:
        return None
    if not isinstance(module, str) or not isinstance(function, str) or not all(
            re.fullmatch(r"[A-Za-z_]\w*", p, re.ASCII) and not keyword.iskeyword(p)
            for p in [*module.split("."), function]):
        raise ValueError("原版对照目标无效")
    if not isinstance(seeds, list) or not 1 <= len(seeds) <= 18:
        raise ValueError("原版对照需要 1 至 18 组种子输入")
    if any(not isinstance(s, list) or len(s) > 8 or not _safe_seed(s) for s in seeds):
        raise ValueError("原版对照仅支持最多 8 个简单字面量参数")
    if len(json.dumps(seeds, allow_nan=False)) > 8192:
        raise ValueError("原版对照的种子输入过长")
    cases = inputs(seeds, limit)
    if not cases:
        raise ValueError("无法生成原版对照输入")
    return dict(version=VERSION, module=module, function=function, seeds=seeds, limit=limit, count=len(cases),
                max_lengths=_max_lengths(cases),
                inputs_sha256=digest(cases), worker_sha256=hashlib.sha256(_source().encode()).hexdigest())


def validate(spec):
    if not isinstance(spec, dict) or not spec or spec.get("version") != VERSION:
        raise ValueError("原版对照格式或版本无效，请重新定方案")
    current = build(spec.get("module"), spec.get("function"), spec.get("seeds"), spec.get("limit"))
    if not current or digest(spec) != digest(current):
        raise ValueError("原版对照输入或检查程序已变化，请重新定方案")


def note(spec):
    sizes = spec.get("max_lengths")
    sizes = sizes if isinstance(sizes, dict) else {}
    span = ""
    if "list" in sizes:
        span += f"列表最长 {sizes['list']} 项。"
    if "str" in sizes:
        span += f"文本最长 {sizes['str']} 个字符。"
    if span:
        span = "计划输入中，" + span
    return (f"原版对照 {spec['count']} 组。{span}独立导入 {spec['module']}.{spec['function']}，"
            "正反两次运行。返回值、可变对象的共享关系、异常类型或输入状态有差异就不保留。")


def coverage_note(info):
    """正常返回的上限只看没有抛异常的调用，0 项也是有效长度。"""
    sizes = info.get("normal_max_lengths", {})
    result = []
    for key, label, unit in (("list", "列表", "项"), ("str", "文本", "个字符")):
        if key in sizes:
            result.append(f"正常返回的{label}输入最长 {sizes[key]} {unit}")
        elif key in info.get("max_lengths", {}):
            result.append(f"含{label}的输入均抛出异常")
    return "，".join(result)


def matched_note(info):
    count, exceptions = info["count"], info.get("exceptions", 0)
    if exceptions:
        note = f"原版对照 {count - exceptions} 组返回值一致，{exceptions} 组异常类型一致"
    else:
        note = f"原版对照 {count} 组一致"
    return "。".join(filter(None, (note, coverage_note(info))))


def _validated(rows, count):
    if not isinstance(rows, list) or len(rows) != count:
        raise ValueError("对照结果数量不符")
    for row in rows:
        if not isinstance(row, list) or len(row) != 4:
            raise ValueError("对照结果格式不完整")
        kind, checksum, preview, links = row
        if links != "" and (kind not in ("list", "tuple", "dict") or not isinstance(links, str)
                            or not re.fullmatch("[0-9a-f]{64}", links)):
            raise ValueError("对照结果中的共享关系无效")
        if kind in ("mutated", "unsupported") and checksum == "" and preview is None:
            continue
        if (not isinstance(kind, str) or kind not in _TYPES or not isinstance(checksum, str)
                or not re.fullmatch("[0-9a-f]{64}", checksum)
                or preview is not None and (type(preview) not in (bool, int, float)
                                            or type(preview).__name__ != kind or not abs(preview) < 10**9)):
            raise ValueError("对照结果类型无效")
    return rows


def _label(row):
    kind, _, preview, _ = row
    if preview is not None:
        return repr(preview)
    return {"mutated": "改动了输入", "unsupported": "无法可靠比较", "exception": "抛出异常",
            "NoneType": "None", "str": "文本", "list": "列表", "tuple": "元组", "dict": "字典"}.get(kind, kind)


def _preview(value):
    """反例可展示短数字和列表形状，不把任意文本或项目返回对象发给模型。"""
    if isinstance(value, list):
        if len(value) > 12:
            return [*map(_preview, value[:3]), f"… 共 {len(value)} 项"]
        return [_preview(v) for v in value]
    if isinstance(value, str):
        return f"<文本 {len(value)} 字符>"
    if type(value) in (int, float) and abs(value) >= 10**9:
        return "<大数>"
    return value


def replay_input(spec, comparison):
    """按已核对的编号重建所选反例，只向本地检查日志写入脱敏输入。"""
    example = comparison.get("example") or {}
    index = example.get("index")
    if type(index) is not int or not 1 <= index <= spec["count"]:
        return ""
    cases = inputs(spec["seeds"], spec["limit"])
    if digest(cases) != spec["inputs_sha256"]:
        raise ValueError("原版对照输入已变化，请重新定方案")
    raw = json.dumps(cases[index - 1], ensure_ascii=False, allow_nan=False)
    if detect_secret(raw):
        return "该组输入可能含有敏感内容，已隐藏。"
    return f"第 {index} 组位置参数（JSON）\n{raw}"


def _example(index, args, old, new):
    return dict(index=index + 1, args=_preview(args), original=_label(old), current=_label(new))


def compare(spec, wt, env, timeout, baseline=None):
    """每次用全新的解释器正反各跑一遍。只向子进程给输入，不传原版答案。"""
    cases = inputs(spec["seeds"], spec["limit"])
    source = _source()
    if (digest(cases) != spec["inputs_sha256"] or len(cases) != spec["count"]
            or hashlib.sha256(source.encode()).hexdigest() != spec["worker_sha256"]):
        raise ValueError("原版对照程序或输入已变化，停止检查")
    if baseline is not None:
        _validated(baseline, len(cases))
    start = time.monotonic()
    check = dict(status="invalid", count=len(cases), inputs_sha256=spec["inputs_sha256"])
    passes = []
    for reverse in (False, True):
        args = cases[::-1] if reverse else cases
        data = dict(module=spec["module"], function=spec["function"], inputs=args)
        left = timeout - (time.monotonic() - start)
        if left <= 0:
            return dict(check, reason="原版对照超时，请减少对照数量或检查函数耗时"), None
        proc = run_process([sys.executable, "-I", "-B", "-c", source], cwd=wt, env=env,
                           input_text=json.dumps(data, separators=(",", ":"), allow_nan=False), timeout=left)
        if proc.timed_out:
            return dict(check, reason="原版对照超时，请减少对照数量或检查函数耗时"), None
        if proc.returncode or len(proc.stdout) > 128000:
            return dict(check, reason="原版对照进程失败，请核对模块路径和运行环境"), None
        try:
            rows = _validated(json.loads(proc.stdout), len(cases))
        except (TypeError, ValueError, OverflowError, RecursionError):
            return dict(check, reason="原版对照输出不完整或格式无效"), None
        passes.append(rows[::-1] if reverse else rows)

    rows, repeated = passes
    for i, (a, b) in enumerate(zip(rows, repeated)):
        if a != b or a[0] in ("mutated", "unsupported"):
            version = "原版" if baseline is None else "改版"
            detail = dict(index=i + 1, args=_preview(cases[i]), forward=_label(a), reverse=_label(b))
            if a == b and a[0] == "unsupported":
                reason = f"原版对照第 {i+1} 组，{version}的数据类型或大小超出对照范围。请核对输入和返回值，必要时另用项目测试"
                return dict(check, reason=reason, example=detail), None
            why = "正反两次结果不一致" if a != b else _label(a)
            return dict(check, status="unstable", reason=f"原版对照第 {i+1} 组，{version}{why}。请检查是否有副作用",
                        example=detail), None
    check.update(results_sha256=digest(rows), exceptions=sum(r[0] == "exception" for r in rows),
                 max_lengths=spec["max_lengths"],
                 normal_max_lengths=_max_lengths(args for args, r in zip(cases, rows) if r[0] != "exception"))
    if baseline is None:
        if check["exceptions"] == len(rows):
            return dict(check, reason="原版对照的每组输入都抛出异常，请核对样例"), None
        return dict(check, status="baseline", differences=0), rows

    different = [i for i, (a, b) in enumerate(zip(baseline, rows)) if a != b]
    if different:
        # 在已经运行过的反例中优先展示较短的输入，长度相同保留原顺序。
        i = min(different, key=lambda j: sum(len(x) for x in cases[j] if isinstance(x, (str, list))))
        example = _example(i, cases[i], baseline[i], rows[i])
        shown = str(example["args"])
        if len(shown) > 96:
            shown = shown[:93] + "…"
        if example["original"] != example["current"]:
            detail = f"原版 {example['original']}，改版 {example['current']}"
        elif baseline[i][:3] == rows[i][:3]:
            detail = "可变对象的共享关系不同，修改返回值时可能连带改变输入或其他结果"
        elif baseline[i][0] == "exception":
            detail = "原版与改版抛出的异常类型不同"
        else:
            detail = f"原版与改版返回的{example['original']}内容不同"
        reason = f"原版对照发现 {len(different)} 组差异。第 {i+1} 组输入 {shown}，{detail}"
        return dict(check, status="different", reason=reason, differences=len(different), example=example), None
    return dict(check, status="matched", differences=0), None
