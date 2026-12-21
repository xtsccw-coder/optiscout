"""从结构化样例生成可供审批的 Python 计时命令。生成时只读语法树，不导入项目。"""
import ast
import doctest
import hashlib
import json
import keyword
import math
import re
import sys
import shlex
import os
from statistics import median

from . import differential
from .privacy import detect_secret


SAMPLING = "python_timeit_v1"


def _case(call, expected):
    if not isinstance(call, ast.Call) or call.keywords or len(call.args) > 8:
        return None
    try:
        args = [ast.literal_eval(arg) for arg in call.args]
        result = ast.literal_eval(expected)
        _literal(args)
        _literal(result)
    except (SyntaxError, ValueError, RecursionError, TypeError):
        return None
    return dict(args=args, expected=result)


def _documented_cases(node):
    """只解析同名函数的直接调用。单个复杂例子不影响相邻的简单例子。"""
    body = ast.get_docstring(node, clean=False)
    if not body or len(body) > 16000:
        return []
    try:
        examples = doctest.DocTestParser().get_examples(body)
    except (ValueError, RecursionError):
        return []
    cases = []
    for example in examples:
        if (example.options or example.exc_msg or len(example.source) + len(example.want) > 800
                or detect_secret(example.source) or detect_secret(example.want)):
            continue
        try:
            call = ast.parse(example.source.strip(), mode="eval").body
        except (SyntaxError, ValueError, RecursionError):
            continue
        if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == node.name:
            case = _case(call, example.want.strip())
            if case and not any(repr(c) == repr(case) for c in cases):
                cases.append(case)
        if len(cases) == 6:
            break
    return cases


def _assertions(tree, module, function):
    """仅识别模块顶层的明确导入，和未装饰测试函数中的直接断言。"""
    imports = {}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and not node.level and node.module == module:
            for alias in node.names:
                if alias.name == function:
                    imports[alias.asname or function] = None
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == module and (alias.asname or "." not in module):
                    imports[alias.asname or module] = function
    if not imports:
        return
    # 对重绑定、同名参数及模糊导入保守跳过，不能把替身函数的答案当成真实契约。
    bindings = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.alias):
            if node.name == "*":
                return
            key = node.asname or node.name.split(".")[0]
        elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            key = node.id
        elif isinstance(node, ast.arg):
            key = node.arg
        elif isinstance(node, (ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)):
            key = node.name
        else:
            continue
        bindings[key] = bindings.get(key, 0) + 1

    for parent in tree.body:
        method = isinstance(parent, ast.ClassDef)
        if method and parent.decorator_list:
            continue
        for test in (parent.body if method else [parent]):
            if (not isinstance(test, ast.FunctionDef) or test.decorator_list
                    or not test.name.startswith("test_")):
                continue
            for stmt in test.body:
                if (isinstance(stmt, ast.Assert) and isinstance(stmt.test, ast.Compare)
                        and len(stmt.test.ops) == 1 and isinstance(stmt.test.ops[0], ast.Eq)):
                    left, right = stmt.test.left, stmt.test.comparators[0]
                elif (method and isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call)
                      and len(stmt.value.args) == 2 and not stmt.value.keywords
                      and isinstance(stmt.value.func, ast.Attribute) and stmt.value.func.attr == "assertEqual"
                      and isinstance(stmt.value.func.value, ast.Name) and stmt.value.func.value.id == "self"):
                    left, right = stmt.value.args
                else:
                    continue
                call, expected = (left, right) if isinstance(left, ast.Call) else (right, left)
                if not isinstance(call, ast.Call) or stmt.end_lineno - stmt.lineno > 12:
                    continue
                fn = call.func
                name, attr = (fn.value, fn.attr) if isinstance(fn, ast.Attribute) else (fn, None)
                if (isinstance(name, ast.Name) and name.id in imports and imports[name.id] == attr
                        and bindings.get(name.id) == 1):
                    if case := _case(call, expected):
                        yield case


def project_cases(spec, available, root, resolve, hashes):
    """只使用扫描时收录的测试，限制文件数、读取总量和样例数，不导入或运行测试。"""
    if not isinstance(spec, dict):
        return [], {}
    module, fn = spec.get("module"), spec.get("function")
    target = available.get(f"{module}.{fn}")
    if not target or not isinstance(module, str) or not isinstance(fn, str):
        return [], {}
    tests = [p for p in hashes if p.endswith(".py") and not detect_secret(p)
             and (p.rsplit("/", 1)[-1].startswith("test_") or p.endswith("_test.py"))]
    tests.sort(key=lambda p: (module.split(".")[-1] not in p.rsplit("/", 1)[-1], p))
    cases, sources = [], {}
    remaining = 2_000_000
    for name in tests[:64]:
        if remaining <= 0:
            break
        try:
            path = resolve(root, name)
            if not path.is_file() or path.stat().st_size > min(256000, remaining):
                continue
            with path.open("rb") as stream:
                raw = stream.read(min(256000, remaining) + 1)
            remaining -= len(raw)
            if len(raw) > 256000 or remaining < 0:
                continue
            tree = ast.parse(raw.decode("utf-8-sig"))
        except (OSError, SyntaxError, ValueError, RecursionError):
            continue
        stem = module.rsplit(".", 1)[-1]
        changed = hashlib.sha256(raw).hexdigest() != hashes[name]
        if changed and name.rsplit("/", 1)[-1] in (f"test_{stem}.py", f"{stem}_test.py"):
            raise ValueError(f"测试文件 {name} 已变化，请重新侦察后再定方案")
        for case in _assertions(tree, module, fn):
            if changed:
                raise ValueError(f"测试文件 {name} 已变化，请重新侦察后再定方案")
            if not target["min_args"] <= len(case["args"]) <= target["max_args"]:
                continue
            if any(repr(c) == repr(case) for c in cases):
                continue
            cases.append(case)
            sources[name] = hashes[name]
            if len(cases) == 6:
                return cases, sources
    return cases, sources


def targets(candidate, root, resolve):
    """仅接受证据行所在的顶层同步函数。只提供定位和参数个数，不展开源码或默认值。"""
    result = {}
    locations = {}
    for loc in candidate.get("locations", []):
        path, _, line = loc.rpartition(":")
        if path.endswith(".py") and line.partition("-")[0].isdigit():
            locations.setdefault(path, set()).add(int(line.partition("-")[0]))
    for path, lines in locations.items():
        parts = path[:-3].split("/")
        if any(not re.fullmatch(r"[A-Za-z_]\w*", p, re.ASCII) or keyword.iskeyword(p) for p in parts):
            continue
        module = ".".join(parts)
        try:
            tree = ast.parse(resolve(root, path).read_text(encoding="utf-8-sig"))
        except (SyntaxError, ValueError, OSError, RecursionError):
            continue
        for node in tree.body:
            if (not isinstance(node, ast.FunctionDef) or node.decorator_list
                    or not node.name.isascii() or None in node.args.kw_defaults
                    or not any(node.lineno <= n <= node.end_lineno for n in lines)
                    or any(isinstance(n, (ast.Yield, ast.YieldFrom)) for n in ast.walk(node))):
                continue
            args = node.args
            count = len(args.posonlyargs) + len(args.args)
            target = dict(min_args=count - len(args.defaults), max_args=8 if args.vararg else min(8, count))
            cases = _documented_cases(node)
            if cases:
                target["examples"] = cases
            result[f"{module}.{node.name}"] = target
    return result


def from_documentation(available, *, comparison_limit=differential.DEFAULT_LIMIT):
    if len(available) != 1:
        return None
    name, target = next(iter(available.items()))
    if len(target.get("examples", [])) < 2:
        return None
    module, _, function = name.rpartition(".")
    try:
        return generate(dict(module=module, function=function, cases=target["examples"]), available,
                        comparison_limit=comparison_limit)
    except ValueError:
        return None


def _literal(value, depth=0):
    """命令仅拼入受限数据字面量，不接受表达式、Shell 元字符或任意代码。"""
    if type(value) in (int, float) and abs(value) <= 10**15:
        return repr(value)
    if value is None or type(value) is bool:
        return repr(value)
    if isinstance(value, str) and re.fullmatch(r"[\w .,:\-]{0,256}", value) and not detect_secret(value):
        return ascii(value)
    if isinstance(value, list) and depth < 4 and len(value) <= 256:
        return "[" + ",".join(_literal(x, depth+1) for x in value) + "]"
    raise ValueError("自动计时仅支持有限数字、布尔值、空值、简单文本及其列表")


def generate(spec, available, *, test_cases=(), comparison_limit=differential.DEFAULT_LIMIT):
    if not isinstance(spec, dict) or set(spec) != {"module", "function", "cases"}:
        raise ValueError("自动计时需要 module、function 和 cases")
    module, fn, cases = spec["module"], spec["function"], spec["cases"]
    name = f"{module}.{fn}"
    target = available.get(name)
    if (not target or not isinstance(fn, str) or not fn.isidentifier()
            or not isinstance(module, str) or not all(p.isidentifier() for p in module.split("."))):
        raise ValueError("自动计时目标必须是证据行所在的 Python 顶层函数")
    if not isinstance(cases, list) or not 2 <= len(cases) <= 6:
        raise ValueError("自动计时需要 2 至 6 组输入与期望输出")
    # 轮换使用不同输入进行计时。函数文档已有的边界行为也必须核对。
    rows, distinct, expected, seeds = [], [], [], []
    docs = target.get("examples", [])
    n_doc = n_test = 0
    for i, case in enumerate([*cases, *docs, *test_cases]):
        if not isinstance(case, dict) or "expected" not in case or set(case) - {"args", "expected", "repeat"}:
            raise ValueError("自动计时样例需要 args 和 expected")
        args, repeat = case.get("args"), case.get("repeat", 1)
        if not isinstance(args, list) or not target["min_args"] <= len(args) <= target["max_args"]:
            raise ValueError("自动计时的参数个数不匹配")
        if type(repeat) is not int or not 1 <= repeat <= 10000:
            raise ValueError("自动计时的输入重复倍数应在 1 至 10000 之间")
        inputs = [_literal(arg) for arg in args]
        if repeat > 1:
            if not args or not isinstance(args[0], (str, list)) or len(args[0]) * repeat > 100000:
                raise ValueError("自动计时只允许重复第一个列表或文本参数，展开后最多 10 万项")
            inputs[0] += "*" + str(repeat)
        # 比较展开后的实际输入，避免把同一组数据的两种写法算成两次核对。
        actual = [args[0] * repeat, *args[1:]] if repeat > 1 else args
        answer = _literal(case["expected"])
        # True、1 和 1.0 的相等比较不能代表函数契约相同。
        same = next((j for j, prev in enumerate(distinct) if prev == actual and repr(prev) == repr(actual)), None)
        if same is not None:
            if i < len(cases):
                raise ValueError("自动计时需要不同的样例输入")
            if expected[same] != answer:
                source = "函数文档" if i < len(cases) + len(docs) else "项目测试"
                raise ValueError(f"自动计时样例与{source}的期望输出不一致，请先核对函数契约")
            continue
        if i >= len(cases) + len(docs):
            n_test += 1
        elif i >= len(cases):
            n_doc += 1
        # 保留未放大的种子，测试负载的 repeat 只用于固定样例，避免对照也重复数万次。
        seeds.append(args)
        distinct.append(actual)
        expected.append(answer)
        rows.append("([" + ",".join(inputs) + "]," + answer + ")")
    if sum(map(len, rows)) > 3500:
        raise ValueError("自动计时样例过长，请给出精简的代表性样例和边界样例")
    # 先装入标准库，再加入工作树。核对模块来源，防止测到系统同名模块。
    path = module.replace(".", "/") + ".py"
    script = (
        "import sys,json,timeit,statistics,pathlib,copy,importlib;"
        "sys.path[:0]=['.','src'];"
        f"m=importlib.import_module('{module}');"
        f"assert pathlib.Path(m.__file__).resolve()==pathlib.Path('{path}').resolve(),'wrong module';"
        f"f=m.{fn};cases=[" + ",".join(rows) + "];"
        "original=copy.deepcopy(cases);"
        "check=lambda:all(repr(f(*a))==repr(y) for a,y in cases)"
        " and repr(cases)==repr(original);"
        "assert check(),'wrong output or modified inputs';"
        "import itertools;cycle=itertools.cycle(cases);"
        "timer=timeit.Timer(lambda:f(*next(cycle)[0]));"
        "n=min(10000,max(1,int(0.02/max(timer.timeit(1),1e-9))));"
        "samples=[t*1000/n for t in timer.repeat(7,n)];"
        "assert check(),'unstable output or modified inputs';"
        "print(json.dumps(dict(ms=statistics.median(samples),samples_ms=samples,loops=n)))"
    )
    interpreter = ('"' + sys.executable + '"') if os.name == "nt" else shlex.quote(sys.executable)
    metric = dict(command=interpreter + ' -I -B -c "' + script + '"', direction="min", json_path="ms",
                  guards=[], sampling=SAMPLING)
    size_note = ""
    if distinct[0] and isinstance(distinct[0][0], (list, str)):
        kind = type(distinct[0][0])
        unit = "项" if kind is list else "个字符"
        first = len(distinct[0][0])
        largest = max(len(args[0]) for args in distinct if args and isinstance(args[0], kind))
        size_note = f"首个参数有 {first} {unit}。"
        if largest > first:
            size_note += f"较大样例（最多 {largest} {unit}）也参与计时。"
    doc_note = f"（补充 {n_doc} 组文档样例）" if n_doc else ""
    if n_test:
        doc_note += f"（补充 {n_test} 组项目测试）"
    note = (f"导入并计时 {name}，前后核对 {len(rows)} 组样例{doc_note}。轮换不同样例预热和计时，"
            + size_note + "测 7 批，取单次耗时中位数（毫秒）。至少快 5% 且改善幅度达到两组中较大波动的 3 倍才保留。")
    if comparison := differential.build(module, fn, seeds, comparison_limit):
        metric["comparison"] = comparison
    else:
        note += "原版对照已在配置中关闭，仅检查固定样例。"
    return metric, note


def timing_result(output):
    data = json.loads(output)
    if not isinstance(data, dict):
        raise ValueError("计时结果必须是对象")
    samples, loops = data.get("samples_ms"), data.get("loops")
    if (not isinstance(samples, list) or len(samples) != 7 or type(loops) is not int or not 1 <= loops <= 10000
            or any(type(x) not in (int, float) or not math.isfinite(x) or x <= 0 for x in samples)):
        raise ValueError("计时样本无效")
    center = median(samples)
    if type(data.get("ms")) not in (int, float) or center != data.get("ms"):
        raise ValueError("计时中位数与原始样本不一致")
    return dict(value=center, samples_ms=samples, loops=loops, mad_ms=median(abs(x-center) for x in samples))


def timing_failure(check):
    """只解释固定的错误类型，不把项目输出直接放进结论。"""
    if check.get("timed_out"):
        return "计时超时，请检查样例规模或函数耗时"
    message = check.get("summary", "").rstrip()
    if message.endswith("AssertionError: wrong module"):
        return "导入了同名的其他模块，请核对模块路径"
    if message.endswith("AssertionError: wrong output or modified inputs"):
        return "样例输出不符或函数改动了输入"
    if message.endswith("AssertionError: unstable output or modified inputs"):
        return "重复计时后样例输出或输入发生变化"
    if message.endswith("TypeError: unhashable type: 'list'"):
        return "函数把列表用作了需要可哈希值的键，请检查嵌套列表等输入"
    if check.get("exit_code") == 0:
        return "计时数据无效，请检查样本或额外的控制台输出"
    return "导入模块或运行计时样例时出错"


def duration(ms):
    if ms < 0.001:
        return f"{ms * 1e6:.4g} 纳秒"
    if ms < 1:
        return f"{ms * 1000:.4g} 微秒"
    return f"{ms:.4g} 毫秒"


def timing_threshold(best, best_mad, current_mad):
    return max(0.05 * best, 3 * max(best_mad, current_mad))
