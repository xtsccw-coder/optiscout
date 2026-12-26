"""依赖清单和锁文件的本地对照。只保留包名与版本，不读取锁文件引用的地址或路径。"""
from collections import Counter, defaultdict
import json
from pathlib import PurePosixPath
import re
import tomllib

from .common import prompt_json
from .privacy import detect_secret

NPM_LOCKS = {"package-lock.json", "npm-shrinkwrap.json"}
GO_SUMS = {"go.sum", "go.work.sum"}
LOCK_NAMES = NPM_LOCKS | GO_SUMS | {"uv.lock", "poetry.lock", "cargo.lock"}
MAX_DETAILS = 24
MAX_CHARS = 6000


def is_manifest(path):
    name = PurePosixPath(path).name.casefold()
    return name in LOCK_NAMES or bool(re.fullmatch(
        r"requirements.*\.txt|pyproject\.toml|package\.json|cargo\.toml|go\.(?:mod|sum)|"
        r".*\.lock|pnpm-lock\.yaml|manifest\.json|plugin\.json|\.python-version|\.nvmrc", name))


def limited_rows(rows, count, chars):
    """按实际提示词中的 JSON 长度计费。单项过长时跳过，保留后续较短的记录。"""
    result = []
    if count <= 0:
        return result
    for row in rows:
        size = len(prompt_json(row)) + 2
        if size <= chars:
            result.append(row)
            chars -= size
            if len(result) == count:
                break
    return result


def _npm_packages(doc):
    if "packages" in doc:  # v2/v3 同时提供两种结构时，优先使用实际安装路径。
        for path, pkg in doc["packages"].items():
            if not path or pkg.get("link") is True or (pkg.get("optional") and not pkg.get("version")):
                continue
            _, sep, name = ("/" + path).rpartition("/node_modules/")
            if sep:
                yield name, pkg.get("version")
        return
    # v1 的同一包可能同时存在于多个嵌套层级。
    stack = [doc["dependencies"]]
    while stack:
        for name, pkg in stack.pop().items():
            yield name, pkg.get("version")
            if "dependencies" in pkg:
                stack.append(pkg["dependencies"])


def _go_sums(text):
    """只保留有校验记录的模块和版本，合并源码包与 /go.mod 的两条记录。"""
    specs = set()
    for line in text.splitlines():
        if not line.strip():
            continue
        fields = line.split()
        if len(fields) != 3:
            raise ValueError("Go 校验记录格式不完整")
        name, version, checksum = fields
        name = re.sub(r"!([a-z])", lambda m: m[1].upper(), name)
        version = version.removesuffix("/go.mod")
        if (not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/[\w.~-]+)*", name, re.ASCII)
                or any(part.startswith(".") or part.endswith(".") for part in name.split("/"))
                or not re.fullmatch(r"v\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+incompatible)?", version, re.ASCII)
                or not re.fullmatch(r"h1:[A-Za-z0-9+/]{43}=", checksum)
                or detect_secret(name) or detect_secret(version)):
            raise ValueError("Go 校验记录无法可靠对照")
        specs.add(f"{name} {version}")
    return sorted(specs)


def lock_packages(filename, text):
    """只比较可识别的版本。同包多版本分别保留，同版多份安装只算一次。"""
    filename = PurePosixPath(filename).name.casefold()
    if filename in GO_SUMS:
        return _go_sums(text)
    if filename in NPM_LOCKS:
        entries = _npm_packages(json.loads(text))
    else:
        meta = tomllib.loads(text)
        packages = meta.get("package", []) if filename == "cargo.lock" and not meta else meta["package"]
        if not isinstance(packages, list):
            raise ValueError("锁文件缺少 package 列表")
        entries = ((pkg["name"], pkg["version"]) for pkg in packages
                   if not (filename == "uv.lock" and "version" not in pkg and {"virtual", "editable"}.intersection(pkg.get("source", {}))))
    specs = set()
    for name, version in entries:
        if (not isinstance(name, str) or not re.fullmatch(r"(?:@[\w.-]+/)?[\w.-]+", name, re.ASCII)
                or not isinstance(version, str) or not re.fullmatch(r"v?[0-9][\w.+!-]*", version, re.ASCII)
                or detect_secret(name) or detect_secret(version)):
            # git、file、URL 等来源无法按版本解释，不把它们当成新增或删除。
            raise ValueError("锁文件含无法可靠对照的版本")
        specs.add(f"{name} {version}")
    return sorted(specs)


def normalize_python_name(name):
    """按 PyPA 包名规范合并连续的点、下划线和连字符。"""
    return re.sub(r"[-_.]+", "-", name).casefold()


def _package_identity(file, spec):
    """返回声明中的原名和可选的 Python 规范名。"""
    filename = PurePosixPath(file).name.casefold()
    if filename in {"pyproject.toml", "uv.lock", "poetry.lock"} or re.fullmatch(r"requirements.*\.txt", filename):
        # ~= 是 Python 版本运算符，~ 在 Go 模块路径中却可以是名字的一部分。
        match = re.match(r"\s*([a-z0-9](?:[a-z0-9._-]*[a-z0-9])?)(?=$|[\s\[(@;!<>=~])",
                         spec, re.ASCII | re.IGNORECASE)
        return (match[1], normalize_python_name(match[1])) if match else ("", None)
    match = re.match(r"[\w@./~-]+", spec)
    return (match[0] if match else ""), None


def dependency_delta(state, profile, manifests, *, python_names=None):
    """按文件、依赖组和包名比较，先抵消完全相同的声明，再配对唯一的改动。"""
    unreadable = set(state.get("baseline_unparsed", [])) | set(profile.get("unparsed_manifests", []))

    def declarations(rows):
        return Counter((d["file"], d["group"], d["spec"]) for d in rows
                       if d["file"] in manifests and d["file"] not in unreadable)

    old = declarations(state.get("baseline_dependencies", []))
    new = declarations(profile["dependencies"])
    unknown = unparsed = 0
    for path in sorted(manifests):
        filename = PurePosixPath(path).name.casefold()
        if filename not in LOCK_NAMES:
            if path in unreadable:
                unparsed += 1
            continue
        before = state.get("baseline_locks", {}).get(path)
        after = profile.get("locked_dependencies", {}).get(path)
        if before is None or after is None:
            # 缺少旧画像、首次引入、移除、超限或解析失败，都不能推断版本变化。
            unknown += 1
            continue
        group = "go_sum" if filename in GO_SUMS else "lock"
        old.update((path, group, spec) for spec in before)
        new.update((path, group, spec) for spec in after)

    groups = defaultdict(lambda: ([], []))
    names = set()
    for side, diff in enumerate((old - new, new - old)):
        for file, group, spec in diff.elements():
            original, python_name = _package_identity(file, spec)
            name = python_name or original
            groups[file, group, name][side].append(spec)
            if python_name and python_names is not None:
                python_names.add(python_name)
            if name:
                names.add(name.casefold().replace("-", "_"))
                names.add(original.casefold().replace("-", "_"))

    result = dict(added=0, removed=0, updated=0, uncompared_locks=unknown, uncompared_manifests=unparsed)

    def paired(group, name, before, after):
        # Go 校验文件可保留历史版本，不能仅凭记录的增删推断实际升级。
        return group != "go_sum" and name and len(before) == len(after) == 1

    for (_, group, name), (before, after) in groups.items():
        if paired(group, name, before, after):
            result["updated"] += 1
        else:
            result["removed"] += len(before)
            result["added"] += len(after)

    def changes():
        for file, group, name in sorted(groups):
            before, after = groups[file, group, name]
            if paired(group, name, before, after):
                yield dict(file=file, group=group, before=before[0], after=after[0])
            else:
                for spec in sorted(before):
                    yield dict(file=file, group=group, before=spec, after=None)
                for spec in sorted(after):
                    yield dict(file=file, group=group, before=None, after=spec)

    result["items"] = limited_rows(changes(), MAX_DETAILS, MAX_CHARS)
    result["omitted"] = result["added"] + result["removed"] + result["updated"] - len(result["items"])
    return result, names


def description(delta, limit=MAX_DETAILS):
    """供终端和 Markdown 共用，避免把文件摘要展示成版本号。"""
    if not delta:
        return []
    lines = [f"依赖记录新增 {delta['added']} 项，移除 {delta['removed']} 项，变更 {delta['updated']} 项"]
    for row in delta["items"][:limit]:
        group = "Go 校验记录" if row["group"] == "go_sum" else row["group"]
        label = f"{row['file']} · {group}"
        lines.append(f"{label}　{row['before'] or '—'} → {row['after'] or '—'}")
    omitted = delta["omitted"] + max(0, len(delta["items"]) - limit)
    if omitted:
        lines.append(f"另有 {omitted} 项未展开")
    if delta["uncompared_locks"]:
        lines.append(f"有 {delta['uncompared_locks']} 份锁文件缺少可比的版本记录")
    if delta.get("uncompared_manifests"):
        lines.append(f"有 {delta['uncompared_manifests']} 份清单无法完整对照，请核对原文件")
    return lines
