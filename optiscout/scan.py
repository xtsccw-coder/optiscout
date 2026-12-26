"""本地只读画像。只有显式选择基线才会运行用户提供的命令。"""
import ast
import fnmatch
import hashlib
import posixpath
import unicodedata
import json
import os
import re
import shutil
import stat
import tomllib
import zlib
from collections import deque
from collections.abc import Mapping
from pathlib import Path

from .common import ID_RE, SENSITIVE_DIRS, check_path, digest
from .dependencies import LOCK_NAMES, is_manifest, limited_rows, lock_packages
from .privacy import detect_secret, normalize_remote, redact, safe_data
from .winutil import fs_path, run_process

SKIP = SENSITIVE_DIRS | {".git", ".hg", ".svn", ".venv", "venv", "env", ".tox", ".nox", "node_modules",
        "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", "dist", "build",
        "target", ".next", "vendor", "coverage", ".runtime", ".gradle", ".idea", ".vs",
        "bin", "obj", "out", "pods", ".dart_tool", ".terraform", ".cache", ".turbo"}
LANG = dict(cc="C++", cxx="C++", svelte="Svelte", scss="SCSS", zig="Zig", tf="Terraform", proto="Proto", py="Python", pyi="Python", js="JavaScript", jsx="JavaScript", ts="TypeScript",
            tsx="TypeScript", mjs="JavaScript", cjs="JavaScript", rs="Rust", go="Go",
            java="Java", cs="CSharp", c="C", h="C", cpp="C++", hpp="C++", rb="Ruby",
            php="PHP", kt="Kotlin", css="CSS", html="HTML", sh="Shell", ps1="PowerShell",
            vue="Vue", swift="Swift", lua="Lua", sql="SQL", dart="Dart", md="Markdown",
            toml="TOML", json="JSON", yaml="YAML", yml="YAML")
CATEGORIES = {"performance", "correctness", "reinvented_wheel", "architecture", "security",
              "tests", "dx", "docs", "feature_gap"}


def git(root, *args, stdin=None):
    if not shutil.which("git"):
        return ""
    r = run_process(["git", "--no-optional-locks", "-c", "core.fsmonitor=false",
                     "-c", "core.untrackedCache=false", *args], cwd=root,
                    input_text=stdin, timeout=20)
    if args[0] in ("check-ignore", "status"):
        if r.timed_out or (r.returncode and not (args[0] == "check-ignore" and r.returncode == 1)):
            reason = "超时" if r.timed_out else f"失败（退出码 {r.returncode}）"
            raise ValueError(f"Git {args[0]} {reason}，无法确认忽略规则或工作区状态，请检查仓库后重试")
    return r.stdout.strip("\r\n") if r.returncode == 0 else ""


def extract_remotes(root):
    remotes = []
    for line in git(root, "remote", "-v").splitlines():
        fields = line.split()
        if len(fields) >= 2:
            remote = normalize_remote(fields[1])
            if remote and remote not in remotes:
                remotes.append(remote)
    return remotes


def project_key(root, remotes, *, prefix=None):
    if remotes:
        if prefix is None:
            prefix = git(root, "rev-parse", "--show-prefix")
        identity = remotes[0] + "/" + prefix.strip("/")
    else:
        identity = os.path.normcase(str(root.resolve()))
    return hashlib.sha256(identity.encode("utf8")).hexdigest()[:16]


def guess_license(content):
    for pattern, name in [
        (r"GNU LESSER|GNU LIBRARY GENERAL|\bLGPL", "LGPL"),
        (r"GNU AFFERO|\bAGPL", "AGPL"), (r"GNU GENERAL|\bGPL", "GPL"),
        (r"BSD[- ]3[- ]CLAUSE|NEITHER THE NAME", "BSD-3-Clause"),
        (r"BSD[- ]2[- ]CLAUSE|REDISTRIBUTIONS OF SOURCE CODE", "BSD-2-Clause"),
        (r"\bISC\b", "ISC"), (r"MOZILLA PUBLIC LICENSE|MPL-2\.0", "MPL-2.0"),
        (r"\bMIT\b|PERMISSION IS HEREBY GRANTED, FREE OF CHARGE", "MIT"),
        (r"APACHE LICENSE|APACHE-2\.0", "Apache-2.0")]:
        if re.search(pattern, content, re.I):
            return name
    return None


def _scan_dirs(base, dirs, exclude):
    return sorted(d for d in dirs if d.lower() not in SKIP and not d.lower().startswith("cmake-build-") and not (base/d).is_symlink()
                  and not (base/d).is_junction() and (base/d).resolve() != exclude
                  and not (base/d/"pyvenv.cfg").exists())


def _git_paths(root, exclude):
    root_path = Path(root)
    pending = deque([""])
    order = [""]
    ready = {}
    batch = []

    def linked(parent):
        # 排队或等待输出期间，任一层目录都可能被换成链接。
        base = root_path
        for part in parent.split("/"):
            base = base / part
            if base.is_symlink() or base.is_junction():
                return True
        return False

    def candidates(parent):
        if parent and linked(parent):
            return
        base = root_path / parent
        entry = next(os.walk(base), None)
        if entry is None:
            return
        _, dirs, names = entry
        for name in _scan_dirs(base, dirs, exclude):
            yield (base / name).relative_to(root).as_posix(), True
        for name in sorted(names):
            yield (base / name).relative_to(root).as_posix(), False

    def flush():
        stdin = "".join(rel + "\0" for rel, _, _ in batch)
        skip = set(git(root, "check-ignore", "--no-index", "-z", "--stdin",
                       stdin=stdin).split("\0"))
        for rel, is_dir, parent in batch:
            if rel in skip:
                continue
            children, paths = ready[parent]
            if is_dir:
                children.append(rel)
                pending.append(rel)
            else:
                paths.append(rel)
        batch.clear()

    while pending:
        size = 0
        # 固定本层目录数，新通过检查的子目录留给下一层。
        for _ in range(len(pending)):
            parent = pending.popleft()
            ready[parent] = ([], [])
            for rel, is_dir in candidates(parent):
                length = len(rel.encode("utf-8")) + 1
                if batch and (len(batch) >= 1024 or size + length > 256 * 1024):
                    flush()
                    size = 0
                batch.append((rel, is_dir, parent))
                size += length
        if batch:
            flush()

        # 按原先排序后的深度优先顺序输出。遇到尚未检查的目录时再扫描下一层。
        # 取舍：为保持这个顺序，已检查但还轮不到输出的路径会暂存在 ready 里，最坏接近全部未忽略路径数。
        # 换来的是 entries、file_hashes 和依赖列表的顺序与逐目录检查时完全一致。
        while order and order[-1] in ready:
            parent = order.pop()
            children, paths = ready.pop(parent)
            order.extend(reversed(children))
            if paths and not (parent and linked(parent)):
                yield from paths


def _ignore_rules(text):
    """无 Git 时按目录解释常见忽略规则，路径分隔符不由普通星号匹配。"""
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        trimmed = line.rstrip(" ")
        if len(trimmed) < len(line) and (len(trimmed) - len(trimmed.rstrip("\\"))) % 2:
            trimmed += " "
        line = trimmed
        negate = line.startswith("!")
        pattern = line.removeprefix("!")
        directory = pattern.endswith("/")
        pattern = pattern.removesuffix("/")
        anchored = "/" in pattern
        pattern = pattern.removeprefix("/")
        if not pattern:
            continue
        # 转成 fnmatch 的字面量写法，保留转义的前导 !、# 及末尾空格。
        pattern = re.sub(r"\\(.)", lambda m: "[" + m[1] + "]" if m[1] in "*?[" else m[1], pattern)
        parts = pattern.replace("[^", "[!").split("/")
        if anchored and parts[-1] == "**":
            parts.append("*")  # a/** 匹配 a 的内容，仍需进入 a 才能处理例外。
        yield negate, directory, anchored, parts


def _match_parts(parts, path):
    """** 可跨零到多层目录。只回退到最近的 **，不递归展开所有组合。"""
    i = j = 0
    star = None
    while j < len(path):
        if i < len(parts) and parts[i] == "**":
            star, start = i, j
            i += 1
        elif i < len(parts) and fnmatch.fnmatch(path[j], parts[i]):
            i += 1
            j += 1
        elif star is not None:
            start += 1
            i, j = star + 1, start
        else:
            return False
    return i == len(parts)


def _local_paths(root, limit, exclude):
    stack = []

    def ignored(name, is_dir):
        # 最深层、最靠后的匹配优先。目录被剪枝后不再解释其内部规则。
        for depth in range(len(stack) - 1, -1, -1):
            rules = stack[depth][1]
            for negate, directory, anchored, parts in reversed(rules):
                if directory and not is_dir:
                    continue
                if anchored:
                    if _match_parts(parts, (*relative[depth:], name)):
                        return not negate
                elif fnmatch.fnmatch(name, parts[0]):
                    return not negate
        return False

    for parent, dirs, names in os.walk(root):
        base = Path(parent)
        while stack and stack[-1][0] != base.parent:
            stack.pop()
        ignore = base / ".gitignore"
        rules = []
        if not ignore.is_symlink() and ignore.is_file() and ignore.stat().st_size <= limit:
            rules = list(_ignore_rules(ignore.read_text("utf-8-sig", errors="replace")))
        relative = base.relative_to(root).parts
        stack.append((base, rules))
        dirs[:] = [d for d in _scan_dirs(base, dirs, exclude) if not ignored(d, True)]
        for name in sorted(names):
            if not ignored(name, False):
                yield (base / name).relative_to(root).as_posix()


def files(root, limit, exclude, hashes=None, skipped_manifests=None, warnings=None, *, use_git=None):
    if use_git is None:
        use_git = (git(root, "rev-parse", "--is-inside-work-tree") == "true"
                   and not git(root, "check-ignore", "--no-index", "."))
    paths = _git_paths(root, exclude) if use_git else _local_paths(root, limit, exclude)
    base = Path(root)
    for rel in paths:
        path = base / rel
        if len(str(path)) > 240:
            path = fs_path(path)
        name = path.name.casefold()
        if (name.startswith(".env") or name in {
                ".git", "config.local.json", "id_rsa", "id_ed25519", ".npmrc", ".pypirc", ".netrc"}
                or path.suffix.lower() in {".pem", ".key", ".pfx", ".p12"}):
            continue
        try:
            # 一次不跟随链接的查询即可同时判断类型和大小。
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode):
                continue
            cap = 8 * 1024 * 1024 if limit == 524288 and name in LOCK_NAMES else limit
            raw = None
            if info.st_size <= cap:
                with path.open("rb") as f:
                    # 不为每个小文件预分配整个上限；文件增长时也不读入超限正文。
                    raw = f.read(info.st_size + 1)
                    if len(raw) > info.st_size:
                        raw += f.read(cap + 1 - len(raw))
            if raw is not None and len(raw) <= cap and b"\0" not in raw:
                try:
                    text = raw.decode("utf-8-sig")
                except UnicodeError:
                    if path.suffix.lower()[1:] not in LANG:
                        raise
                    text = raw.decode("gbk")
                    if warnings is not None:
                        warnings.append(f"{rel} 按 GBK 读取")
                if hashes is not None:
                    hashes[rel] = hashlib.sha256(raw).hexdigest()
                yield rel, text
                continue
        except (OSError, UnicodeError):
            if warnings is not None and len(warnings) < 100:
                warnings.append(f"{redact(rel)} 无法读取或解码")
        if skipped_manifests is not None and is_manifest(rel):
            skipped_manifests.append(rel)


def parse_manifest(rel, text, p):
    name = Path(rel).name
    deps = p["dependencies"]
    def add(group, entries):
        if isinstance(entries, list):
            for entry in entries:
                deps.append({"file": rel, "group": group, "spec": str(entry)})
        elif isinstance(entries, dict):
            for key, spec in entries.items():
                add(group, [f"{key} {spec}"])
        elif entries is not None:
            raise ValueError("依赖清单格式无效")

    def root_license(value):
        if "/" in rel:
            return
        if isinstance(value, dict):
            p["license_file"] = value.get("file")
            value = value.get("text")
        if isinstance(value, str) and not p["license"]:
            p["license"] = value

    def entry(value):
        if value:
            p["entries"].append(f"{rel} → {value}")

    if fnmatch.fnmatch(name, "requirements*.txt"):
        add("pip", [line.split(" #")[0].strip() for line in text.splitlines()
                    if line.strip() and not line.lstrip().startswith(("#", "-"))])
        p["tests"].add("python -m pytest")
    elif name == "pyproject.toml":
        obj = tomllib.loads(text)
        project = obj.get("project", {})
        add("project", project.get("dependencies"))
        add("build", obj.get("build-system", {}).get("requires"))
        for field in (project.get("optional-dependencies", {}), obj.get("dependency-groups", {})):
            for group, entries in field.items():
                add(group, entries)
        poetry = obj.get("tool", {}).get("poetry", {})
        add("poetry", poetry.get("dependencies"))
        for group, fields in poetry.get("group", {}).items():
            add(group, fields.get("dependencies"))
        entry(project.get("scripts") or poetry.get("scripts"))
        root_license(project.get("license"))
        p["tests"].add("python -m pytest")
    elif name == "Cargo.toml":
        obj = tomllib.loads(text)
        for scope in (obj, obj.get("workspace", {}), *obj.get("target", {}).values()):
            for group in ("dependencies", "dev-dependencies", "build-dependencies"):
                add(group, scope.get(group))
        p["tests"].add("cargo test")
        root_license(obj.get("package", {}).get("license"))
        entry(obj.get("bin"))
    elif name == "go.mod":
        block = False
        for line in text.splitlines():
            line = line.split("//")[0].strip()
            if re.fullmatch(r"require\s*\(", line):
                block = True
            elif line == ")":
                block = False
            elif line and (block or re.match(r"require\s+", line)):
                add("require", [re.sub(r"^require\s+", "", line).strip()])
        p["tests"].add("go test ./...")
    elif name in ("package.json", "manifest.json", "plugin.json"):
        obj = json.loads(text)
        if name == "package.json":
            for group in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
                if group in obj and not isinstance(obj[group], dict):
                    raise ValueError("npm 依赖必须是对象")
                add(group, obj.get(group))
            if "contributes" in obj:
                p["plugins"].add("VS Code")
            if "test" in obj.get("scripts", {}):
                p["tests"].add("npm test")
            entry(obj.get("main") or obj.get("bin") or obj.get("module"))
            root_license(obj.get("license"))
        elif name == "plugin.json":
            p["plugins"].add("Claude Code")
        elif "manifest_version" in obj:
            p["plugins"].add("Chrome")
        elif "minAppVersion" in obj and "id" in obj:
            p["plugins"].add("Obsidian")
    elif name == "SKILL.md":
        p["plugins"].add("Claude Code")


# 小项目和短文件直接保留原文，避免压缩开销。计数按字符，不是内存硬上限。
COMPACT_AFTER = 2 * 1024 * 1024


class SourceSnapshot(Mapping):
    """保留扫描当时的原文，按需解压。列路径和判断文件存在都不展开正文。"""
    def __init__(self, data):
        self._data = data

    def __len__(self):
        return len(self._data)

    def __iter__(self):
        return iter(self._data)

    def __contains__(self, path):
        return path in self._data

    def __getitem__(self, path):
        body = self._data[path]
        return zlib.decompress(body).decode("utf8") if isinstance(body, bytes) else body

    def nonempty_paths(self):
        return (k for k, body in self._data.items() if body)

    def subset(self, paths):
        return SourceSnapshot({k: self._data[k] for k in paths})


def _compact_text(text):
    packed = zlib.compress(text.encode("utf8"), level=1, wbits=14)
    return packed if len(packed) < len(text) else text


def _git_profile(root):
    # 非仓库只需一次探测；子目录仍按实际仓库前缀区分项目。
    inside, _, prefix = git(root, "rev-parse", "--is-inside-work-tree", "--show-prefix").partition("\n")
    if inside.strip() != "true":
        return dict(head=None, dirty=None, remotes=[]), "", False
    status = git(root, "status", "--porcelain=v2", "--branch", "--no-ahead-behind", "--ignore-submodules=all")
    head = None
    dirty = False
    for line in status.splitlines():
        if line.startswith("# branch.oid "):
            value = line.removeprefix("# branch.oid ")
            head = None if value == "(initial)" else value
        elif line and not line.startswith("# "):
            dirty = True
    # 父仓库可能整体忽略目标子目录；此时只解释目标内部的忽略规则。
    use_git = not prefix or not git(root, "check-ignore", "--no-index", ".")
    return dict(head=head, dirty=dirty, remotes=extract_remotes(root)), prefix, use_git


def profile(root, cfg, exclude=None, *, compact=False):
    root = Path(root).resolve()
    check_path(root)
    if not root.is_dir():
        raise ValueError("目标目录不存在")
    git_info, prefix, use_git = _git_profile(root)
    p = dict(name=root.name, languages={}, files=0, lines=0, dependencies=[], entries=[],
             file_hashes={}, project_key=project_key(root, git_info["remotes"], prefix=prefix),
             plugins=set(), tests=set(), license=None, warnings=[], git=git_info)
    source = {}
    sizes = {}
    shapes = []
    chars = 0
    skipped = []
    for rel, text in files(root, cfg["max_file_bytes"], exclude, p["file_hashes"], skipped, p["warnings"],
                           use_git=use_git):
        name = Path(rel).name
        lang = {"Dockerfile": "Dockerfile", "Makefile": "Makefile"}.get(name, LANG.get(Path(rel).suffix[1:].lower(), "其他"))
        counts = p["languages"].setdefault(lang, dict(files=0, lines=0))
        rows = text.splitlines()
        n = len(rows)
        shapes.append((rel, bytes(map(_line_shape, rows))))
        counts["files"] += 1
        counts["lines"] += n
        p["files"] += 1
        p["lines"] += n
        nested = any(part.lower() in {"tests", "test", "fixtures", "examples", "samples"}
                     for part in Path(rel).parts[:-1])
        if not nested and name in ("__main__.py", "Program.cs", "Main.java", "lib.rs", "server.ts", "cli.py", "manage.py",
                                   "main.py", "main.rs", "main.go", "index.js", "index.ts", "app.py"):
            p["entries"].append(rel)
        if (name.startswith("test_") and name.endswith(".py")
                and not any(part.lower() in {"fixtures", "examples", "samples"} for part in Path(rel).parts[:-1])):
            p["tests"].add("python -m unittest discover -s tests")
        previous = len(p["dependencies"])
        try:
            if name.casefold() in LOCK_NAMES:
                p.setdefault("locked_dependencies", {})[rel] = lock_packages(name, text)
            else:
                parse_manifest(rel, text, dict(p, tests=set(), entries=[]) if nested else p)
        except (ValueError, TypeError, AttributeError, KeyError, RecursionError):
            del p["dependencies"][previous:]
            p.setdefault("unparsed_manifests", []).append(rel)
            p["warnings"].append(f"{rel} 无法完整解析")
        sizes[rel] = len(text)
        chars += len(text)
        pack = compact and chars > COMPACT_AFTER and len(text) >= 4096
        source[rel] = _compact_text(text) if pack else text
    if compact:
        source = SourceSnapshot(source)
        source.sizes = sizes
    if skipped:
        p.setdefault("unparsed_manifests", []).extend(skipped)
        p["warnings"].append(f"{len(skipped)} 份依赖或配置文件超出扫描限制或无法读取，未作版本对照")
    declared_file = p.pop("license_file", None)
    if not p["license"] and isinstance(declared_file, str):
        # 只允许已扫描的相对路径，不额外打开清单指定的文件。
        p["license"] = guess_license(source.get(posixpath.normpath(declared_file), ""))
    if not p["license"]:
        for name in source:
            if "/" not in name and name.upper().startswith(("LICENSE", "COPYING")):
                p["license"] = guess_license(source[name])
                if p["license"]:
                    break
    for key in ("plugins", "tests"):
        p[key] = sorted(p[key])
    p["outline"] = outline(shapes)
    return safe_data(p), source


def baseline(root, commands):
    results = []
    for kind in ("test", "bench"):
        command = commands.get(kind)
        if not command:
            continue
        try:
            r = run_process(command if isinstance(command, list) else
                            (["cmd.exe", "/d", "/s", "/c", command] if os.name == "nt" else
                             ["/bin/sh", "-c", command]), cwd=root, timeout=commands["timeout"])
            results.append(dict(kind=kind, seconds=round(r.elapsed, 4), exit_code=r.returncode,
                                timed_out=r.timed_out, ok=r.returncode == 0))
        except OSError:
            results.append(dict(kind=kind, ok=False, error="启动失败"))
    return results


def _spread(paths, limit):
    """有序等距抽样，避免长目录占光名额，兼顾排序末尾的模块。"""
    if len(paths) <= limit:
        return paths
    if limit <= 1:
        return paths[:limit]
    return [paths[i * (len(paths) - 1) // (limit - 1)] for i in range(limit)]


def _line_shape(row):
    """一行代码的缩进和长度，压成 0 到 89 的一个数。空行是 0。"""
    row = row.rstrip().expandtabs(4)
    body = row.lstrip()
    return max(1, min(14, -(-len(body) // 6))) * 6 + min(5, (len(row) - len(body)) // 4) if body else 0


def outline(shapes, limit=24000):
    """面板热场用的行轮廓，只有缩进和长度，不含代码内容。大项目按固定步长合并相邻行。"""
    step = max(1, -(-sum(len(rows) for _, rows in shapes) // limit))
    return {"step": step, "files": [
        [rel, len(rows), "".join(chr(35 + max(rows[i:i + step])) for i in range(0, len(rows), step))]
        for rel, rows in shapes]}


def analyst_profile(data):
    """完整依赖和锁定版本留在本地，限制单份画像占用的模型输入。"""
    local = {"file_hashes", "outline", "project_key", "locked_dependencies", "unparsed_manifests"}
    context = {k: v for k, v in data.items() if k not in local}
    deps = data["dependencies"]
    sample = limited_rows(_spread(deps, 120), 120, 12000)
    if len(sample) < len(deps):
        context.update(dependencies=sample, dependencies_omitted=len(deps) - len(sample))
    return context


def symbol_outline(snippets, source, limit=6000):
    """Separate metadata preserves exact source lines and evidence offsets."""
    result = {}
    for name in snippets:
        if limit < 70:
            break
        if not name.endswith((".py", ".pyi", ".ts", ".tsx", ".js", ".go", ".rs", ".java", ".cs", ".cpp")):
            continue
        body = source[name]
        try:
            if name.endswith((".py", ".pyi")):
                defs = [n for n in ast.parse(body).body
                        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
                rows = [f"{n.lineno}-{n.end_lineno} {n.name}" +
                        ("(" + ", ".join(a.arg for a in n.args.args) + ")" if hasattr(n, "args") else "")
                        for n in defs]
            else:
                rows = [f"{i} {line.strip()[:120]}" for i, line in enumerate(body.splitlines(), 1)
                        if re.match(r"^(?:(?:export|public|abstract|async|pub|static) )*(?:class|interface|function|func|fn|struct) ", line)]
        except (SyntaxError, RecursionError, ValueError):
            continue
        for row in _spread(rows, 8):
            cost = len(row) + 3 + (len(name) if name not in result else 0)
            if cost <= limit and not detect_secret(row):
                result.setdefault(name, []).append(row)
                limit -= cost
    return result


def excerpts(source, budget, *, entries=(), index=None):
    """按路径和正文字符共同计费。保持连续原文及原始行号，文件索引只供定位。"""
    nonempty = source.nonempty_paths() if isinstance(source, SourceSnapshot) else (k for k in source if source[k])
    paths = sorted(k for k in nonempty if k.rpartition("/")[2].casefold() not in LOCK_NAMES
                   and not detect_secret(k))
    code = [k for k in paths if Path(k).suffix[1:].lower() in LANG
            and Path(k).suffix.lower() not in (".md", ".json", ".toml", ".yaml", ".yml")]
    entry_set = set(entries)
    original_budget = budget
    auxiliary = [k for k in code if {"tests", "test", "fixtures", "examples", "samples", "generated"}
                 .intersection(k.casefold().split("/")[:-1]) or Path(k).name.startswith("test_")]
    if auxiliary and len(auxiliary) < len(code):
        aux = set(auxiliary)
        code = [k for k in code if k not in aux]
    else:
        aux = set()
    main, first, others = [], [], []
    dirs = set()
    for path in code:
        parent, _, name = path.rpartition("/")
        common_entry = name in ("main.py", "app.py", "__main__.py", "main.go", "main.rs", "index.ts", "index.js")
        if path in entry_set or (common_entry and not any(
                part.lower() in {"tests", "test", "fixtures", "examples", "samples"} for part in parent.split("/"))):
            main.append(path)
        elif parent not in dirs:
            first.append(path)
        else:
            others.append(path)
        dirs.add(parent)
    # For medium-sized projects spend the budget on fewer coherent modules.
    # Keep the broad sampling strategy for very large trees.
    if 8 <= len(code) <= 160 and budget >= 12000 and index is not None:
        sizes = getattr(source, "sizes", {})
        def size(k):
            return sizes.get(k, 0) if isinstance(source, SourceSnapshot) else len(source[k])
        ranked = list(dict.fromkeys(main + sorted(first + others, key=lambda k: (
            Path(k).suffix.lower() in (".css", ".html"), -size(k), k))))
        slots = max(len(main), budget // 4300)
        if len(ranked) > slots and sum(size(k) for k in ranked) > budget:
            core = ranked[:slots]
            reserve = min(budget // 6, sum(len(k) for k in paths if k not in core))
            for k in paths:
                if k not in core and len(k) <= reserve:
                    index.append(k)
                    reserve -= len(k)
                    budget -= len(k)
            code = core
            first, others = [k for k in core if k not in main], []
    # 大项目为未摘录的文件名预留最多 1/4，其余尽量给每段留出约 160 字。
    typical = 160 + sum(map(len, code)) // max(1, len(code))
    reserve = min(budget // 4, sum(map(len, code))) if index is not None and len(code) * typical > budget else 0
    # 防止入口只剩导入语句。额外份额最多占正文预算的十分之一，短入口会归还余量。
    extra = min(1040, (budget - reserve) // (10 * len(main))) if main else 0
    if len(code) * typical <= budget - reserve:
        extra = min(extra, (budget - reserve - len(code) * typical) // max(1, len(main)))
    slots = max(1, (budget - reserve - extra * len(main)) // typical)
    selected = []
    for group in (main, first, others):
        selected.extend(_spread(group, slots - len(selected)))
    if reserve:
        covered = set(selected)
        missing = [k for k in code if k not in covered]
        count = len(missing) * reserve // max(1, sum(map(len, missing)))
        for path in _spread(missing, count):
            if len(path) <= reserve:
                index.append(path)
                reserve -= len(path)
                budget -= len(path)
    # 短文件让出的预算依次用于剩余源码、配置和文档。
    chosen = set(selected)
    rest = [k for k in code if k not in chosen]
    code_set = set(code)
    rest.extend(k for k in paths if k not in code_set and k not in aux)
    rest.extend(sorted(aux))
    aux_left = original_budget // 8
    out = {}
    prepaid = set(index or ())
    for i, rel in enumerate(selected + rest):
        if budget <= 0:
            break
        left = max(1, len(selected) - i)
        path_cost = 0 if rel in prepaid else len(rel)
        bonus_left = max(0, min(len(main), len(selected)) - i)
        share = (budget - bonus_left * extra) // left + (extra if bonus_left else 0)
        allowance = min(16000, budget - path_cost, max(1, share - path_cost))
        if rel in aux:
            allowance = min(allowance, aux_left)
        if allowance <= 0 or (original_budget > 12000 and i >= len(selected) and allowance < 80 and rel in prepaid):
            continue
        # 必须先脱敏再截断，避免在凭据中间截断导致模式识别失败。
        body = source[rel]
        end = body.find("\n", allowance)
        text = redact(body if end < 0 else body[:end])
        if len(text) > allowance:
            cut = text.rfind("\n", 0, allowance)
            text = text[:cut + 1] if cut >= 0 else ""
        if text:
            out[rel] = text
            if rel in aux:
                aux_left -= len(text)
            budget -= path_cost + len(text)
    if index is not None:
        for path in auxiliary:
            if path not in out and path not in index and len(path) <= budget:
                index.append(path)
                budget -= len(path)
        index[:] = [k for k in index if k not in out]
    return out


def stable_key(item):
    paths = {posixpath.normpath(str(loc).replace("\\", "/").rpartition(":")[0])
             for loc in (item.get("locations") or [])}
    title = unicodedata.normalize("NFKC", str(item.get("title", ""))).casefold()
    return digest([item.get("category"), sorted(paths), " ".join(title.split())])


def assign_id(item, seen, fallback):
    cid = item.get("id")
    if not isinstance(cid, str) or not ID_RE.fullmatch(cid) or cid in seen:
        cid = fallback
        for i in range(len(seen) + 1):
            if cid not in seen:
                break
            cid = f"{fallback}-{i}"
        item.update(id=cid, status="unverified")
        item["issues"].append("编号无效或重复")
    seen.add(cid)


def verify(item, source, measurements=()):
    item = dict(item)
    errors = []
    locations = item.get("locations")
    evidence = item.get("evidence")
    if not isinstance(locations, list) or not locations:
        errors.append("缺少位置")
        locations = []
    locations = [str(loc).replace("\\", "/") for loc in locations]
    item["locations"] = locations
    snippets = evidence if isinstance(evidence, list) else [evidence]
    windows = []
    for loc in locations:
        file, _, line = loc.rpartition(":")
        match = re.fullmatch(r"([0-9]{1,10})(?:-([0-9]{1,10}))?", line)
        if file not in source:
            errors.append("文件不存在或不在扫描范围")
            continue
        lines = source[file].splitlines()
        start, end = (int(match[1]), int(match[2] or match[1])) if match else (0, 0)
        if not 1 <= start <= end <= len(lines):
            errors.append("行号越界")
            continue
        windows.append((lines, start, end))
    for index, snippet in enumerate(snippets):
        if isinstance(snippet, dict) and snippet in measurements:
            continue
        matches = [windows[index]] if len(windows) == len(snippets) else windows
        fragment = "\n".join(snippet.splitlines()) if isinstance(snippet, str) else ""
        extra = max(0, len(fragment.splitlines()) - 1)
        if not fragment.strip() or not any(
                fragment in "\n".join(lines[max(0, start-2):end+1+extra])
                for lines, start, end in matches):
            errors.append("证据无法匹配")
    if not snippets:
        errors.append("证据缺失")
    impact = item.get("impact")
    fields = [item.get("title"), *snippets, *locations, item.get("verify"),
              impact.get("reason") if isinstance(impact, dict) else None]
    hints = item.get("search_hints")
    fields.extend(hints if isinstance(hints, list) else [hints])
    stype = next((kind for value in fields if isinstance(value, str)
                  and (kind := detect_secret(value))), None)
    if stype:
        errors.append(f"疑似密钥（{stype}），仅记录类型和位置")
        item = dict(id=redact(item.get("id", "")), locations=[redact(x) for x in locations],
                    title=f"疑似密钥（{stype}）", category="security", secret_type=stype,
                    evidence=f"[疑似密钥:{stype}]", effort="未知", risk="未知", verify="manual",
                    search_hints=[], impact=dict(level="high", reason="需人工确认"))
    if not isinstance(item.get("id"), str) or not ID_RE.fullmatch(item["id"]):
        errors.append("编号无效")
    if not isinstance(item.get("category"), str) or item["category"] not in CATEGORIES:
        errors.append("未知类别")
    for field in ("id", "title", "effort", "risk", "verify"):
        if not isinstance(item.get(field), str) or not item[field].strip():
            errors.append(f"缺少 {field}")
    impact = item.get("impact")
    if not isinstance(impact, dict) or impact.get("level") not in ("high", "med", "low") or not impact.get("reason"):
        errors.append("影响缺少等级或理由")
    if not isinstance(item.get("search_hints"), list) or not all(isinstance(q, str) for q in item["search_hints"]):
        errors.append("检索词格式错误")
        item["search_hints"] = []
    normalized = [" ".join(unicodedata.normalize("NFKC", x).split()) if isinstance(x, str) else x
                  for x in snippets]
    return dict(safe_data(item), stable_key=stable_key(item), evidence_hash=digest(normalized)[:16],
                lifecycle_status="open", status="unverified" if errors else "verified", issues=errors)
