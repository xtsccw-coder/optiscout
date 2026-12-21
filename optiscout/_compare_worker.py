"""由 optiscout 在独立解释器中运行。只从标准输入接收固定目标与 JSON 数据。"""
import contextlib
import hashlib
import importlib
import json
import math
import os
from pathlib import Path
import sys


def fingerprint(value, containers=None):
    """只接受内置类型，同时按遍历顺序记录可变容器。"""
    # 允许多个参数同时达到 4,097 项，并给容器本身和嵌套层级留出预算。
    left = 32768

    def visit(item, level=0):
        nonlocal left
        left -= 1
        if left < 0 or level > 10:
            raise ValueError
        kind = type(item)
        if kind is tuple or kind is list or kind is dict:
            if len(item) > left:
                raise ValueError
            if containers is not None and kind is not tuple:
                containers.append(item)
            if kind is dict:
                for key, child in item.items():
                    visit(key, level + 1)
                    visit(child, level + 1)
            else:
                for child in item:
                    visit(child, level + 1)
        elif kind is str:
            if len(item) > 8192:
                raise ValueError
            left -= len(item) // 16
            if left < 0:
                raise ValueError
        elif kind is int:
            if item.bit_length() > 1024:
                raise ValueError
        elif kind is float:
            if not math.isfinite(item):
                raise ValueError
        elif item is not None and kind is not bool:
            raise ValueError

    visit(value)
    return hashlib.sha256(repr(value).encode("utf8", "surrogatepass")).hexdigest()


def sharing(inputs, outputs):
    """只对重复出现的容器编号求摘要。地址不出进程，跨次运行比较的是相对关系。"""
    if not outputs:
        return ""
    first = {id(obj): i for i, obj in enumerate(inputs)}
    links = []
    for i, obj in enumerate(outputs, len(inputs)):
        origin = first.setdefault(id(obj), i)
        if origin != i:
            links.append((i, origin))
    return hashlib.sha256(repr(links).encode("ascii")).hexdigest() if links else ""


def observe(func, args):
    before, after = [], []
    original = fingerprint(args, before)
    try:
        value = func(*args)
    except Exception as exc:
        # 不收集异常正文。仅比较异常类型，避免把项目数据写入证据。
        kind = type(exc)
        row = ["exception", fingerprint((kind.__module__, kind.__qualname__)), None, ""]
    else:
        objects = []
        checksum = fingerprint(value, objects)
        preview = value if type(value) in (int, float, bool) and abs(value) < 10**9 else None
        row = [type(value).__name__, checksum, preview, sharing(before, objects)]
    # 保留原对象的引用，才能认出“用等值副本替换输入中的一行”。
    if (fingerprint(args, after) != original or len(before) != len(after)
            or any(a is not b for a, b in zip(before, after))):
        return ["mutated", "", None, ""]
    return row


def main():
    data = json.load(sys.stdin.buffer)
    module = data["module"]
    inputs = data["inputs"]
    # 项目打印的信息不属于对照结果。限制输出只包含摘要和可安全展示的小数字。
    with open(os.devnull, "w", encoding="utf8") as sink, \
            contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
        # Project imports must not receive the collector's __main__ namespace.
        import types
        sys.modules["__main__"] = types.ModuleType("__main__")
        sys.path[:0] = [".", "src"]
        mod = importlib.import_module(module)
        if Path(mod.__file__).resolve() != Path(module.replace(".", "/") + ".py").resolve():
            raise ValueError
        func = getattr(mod, data["function"])
        if not callable(func):
            raise ValueError
        rows = []
        for args in inputs:
            try:
                rows.append(observe(func, args))
            except (ValueError, TypeError, RecursionError, OverflowError):
                rows.append(["unsupported", "", None, ""])
    print(json.dumps(rows, allow_nan=False, separators=(",", ":")))


if __name__ == "__main__":
    try:
        main()
    except BaseException:
        sys.exit(1)
