"""独立工作树的 Git 操作。所有路径来自已核对的仓库和计划，绝不沿用外部索引。"""
import fnmatch
import hashlib
import os
import re
from pathlib import Path, PurePosixPath

from .plan import _path
from .privacy import redact
from .snapshot import Tamper, reparse, safe_tree
from .winutil import fs_path, run_process

LICENSE_NAMES = ("LICENSE", "LICENSE.*", "LICENSE-*", "COPYING", "COPYING.*")
PROTECTED = (*LICENSE_NAMES,
             ".github/workflows/**", ".gitlab-ci.yml", ".git/hooks/**",
             "CLAUDE.md", "AGENTS.md", "GEMINI.md", ".cursorrules", ".cursor/**",
             ".claude/**", ".codex/**", ".gemini/**", ".git/**", ".githooks/**",
             "hooks/**", ".husky/**", ".pre-commit-config.yaml", ".gitmodules",
             ".gitattributes", ".lfsconfig")
OID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")


class Violation(ValueError):
    pass


class RoundLimit(Violation):
    """A reversible size limit, never used for path or integrity violations."""



def local_env(cache=None):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    # 只影响子进程。禁用钩子、自动维护、传输、隐式跟踪和可选索引刷新。
    env.update(GIT_ALLOW_PROTOCOL="", GIT_NO_REPLACE_OBJECTS="1", GIT_OPTIONAL_LOCKS="0",
               GIT_TERMINAL_PROMPT="0", PYTHONDONTWRITEBYTECODE="1")
    if cache is not None:
        cache = Path(cache)
        env.update(CARGO_TARGET_DIR=str(cache / "cargo"), DOTNET_CLI_HOME=str(cache / "dotnet"),
                   NPM_CONFIG_CACHE=str(cache / "npm"), GOCACHE=str(cache / "go"), GOENV="off",
                   HYPOTHESIS_STORAGE_DIRECTORY=str(cache / "hypothesis"),
                   PYTEST_ADDOPTS=(env.get("PYTEST_ADDOPTS", "") + " -p no:cacheprovider").strip(),
                   COVERAGE_FILE=str(cache / ".coverage"), RUFF_CACHE_DIR=str(cache / "ruff"),
                   MYPY_CACHE_DIR=str(cache / "mypy"))
    options = {"core.hooksPath": os.devnull, "core.fsmonitor": "false",
               "core.longpaths": "true", "maintenance.auto": "false", "gc.auto": "0",
               "branch.autoSetupMerge": "false", "submodule.recurse": "false",
               "core.untrackedCache": "false", "commit.gpgSign": "false"}
    env["GIT_CONFIG_COUNT"] = str(len(options))
    for i, (key, value) in enumerate(options.items()):
        env[f"GIT_CONFIG_KEY_{i}"] = key
        env[f"GIT_CONFIG_VALUE_{i}"] = value
    return env


def git(cwd, *args, raw=False):
    if args[0] in ("add", "write-tree", "restore", "reset", "switch"):
        safe_tree(cwd)
    elif args[:2] == ("worktree", "remove"):
        # 只有确认不存在时，才允许 Git 直接移除已失效的注册记录。
        tree = Path(args[-1])
        try:
            tree.lstat()
        except FileNotFoundError:
            pass
        else:
            safe_tree(tree)
    result = run_process(["git", *map(str, args)], cwd=cwd, env=local_env(), timeout=90)
    if result.timed_out or result.returncode:
        raise ValueError("Git 操作失败，" + (redact(result.stderr).strip()[:400] or "请检查超时和仓库状态"))
    if raw:
        return result.stdout_bytes
    return result.stdout_bytes.decode("utf8").rstrip("\r\n")


def head(root):
    return git(root, "rev-parse", "--verify", "HEAD")


def status(root):
    return git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignore-submodules=none")


def dirty_files(root):
    entries = iter(status(root).split("\0"))
    names = []
    for item in entries:
        if item:
            names.append(item[3:])
            if set(item[:2]) & {"R", "C"}:
                names.append(next(entries))
    return [redact(name).replace("\n", " ").replace("\r", " ") for name in names]


def repository(root, folder):
    try:
        top = Path(git(root, "rev-parse", "--show-toplevel")).resolve()
        if top != root:
            raise ValueError
    except (OSError, ValueError) as exc:
        raise ValueError(f'目标须为 Git 仓库根目录，请安装 Git，在 "{root}" 运行 git init 并做首次提交，再重新定方案') from exc
    if folder.is_relative_to(root) or root.is_relative_to(folder):
        raise ValueError("运行目录和项目必须分开，请在项目外指定 --run-dir 重新侦察")
    try:
        git(root, "worktree", "list", "--porcelain")
    except ValueError as exc:
        raise ValueError("Git 不支持 worktree，请升级后运行 git worktree list 检查") from exc


def check_location(root, wt, state, *, cleanup=False):
    """先验管理目录和反向指针。清理允许提交改变或工作树已被手工删除。"""
    branch = state["branch"]
    pattern = rf"optiscout/{re.escape(state['plan_id'])}-\d{{8}}-\d{{6}}(?:-fork\d+)?"
    exists = os.path.lexists(wt)
    if (not re.fullmatch(pattern, branch) or str(wt) != state["worktree"]
            or not OID.fullmatch(state["final_commit"])
            or not exists and not cleanup or exists and reparse(wt.lstat())):
        raise ValueError("独立工作树或分支标识异常，请检查现场")
    common = Path(git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()
    admin = Path(state["git_dir"]).resolve()
    gitdir_file = admin / "gitdir"
    if not os.path.lexists(gitdir_file):
        raise ValueError("独立工作树的 Git 管理记录已被清理或不存在，请核对后手动删除分支")
    if admin.parent != common / "worktrees" or reparse(gitdir_file.lstat()):
        raise ValueError("独立工作树的 Git 管理目录有变化，请检查现场")
    back = Path(gitdir_file.read_text("utf8").strip())
    if (back.parent.resolve() != wt or back.name != ".git"
            or git(root, "rev-parse", "--symbolic-full-name", "HEAD") == "refs/heads/" + branch):
        raise ValueError("独立工作树的 HEAD、分支或 Git 目录有变化，请检查现场")
    if exists:
        marker = wt / ".git"
        if (not marker.is_file() or reparse(marker.lstat()) or marker.lstat().st_nlink != 1
                or Path(git(wt, "rev-parse", "--absolute-git-dir")).resolve() != admin):
            raise ValueError("工作树的 Git 管理目录不符，请检查现场")
    if not cleanup:
        safe_tree(wt)
        if git(wt, "symbolic-ref", "HEAD") != "refs/heads/" + branch or head(wt) != state["final_commit"]:
            raise ValueError("独立工作树的 HEAD 或分支有变化，请检查现场")


def remove_worktree(root, wt, state):
    check_location(root, wt, state, cleanup=True)
    ref = "refs/heads/" + state["branch"]
    # 按当前真实值做条件删除，禁止删掉被其他工作树占用的分支。
    for block in git(root, "worktree", "list", "--porcelain", "-z").split("\0\0"):
        fields = block.split("\0")
        if "branch " + ref in fields and Path(fields[0].removeprefix("worktree ")).resolve() != wt:
            raise ValueError("改进分支正由其他工作树使用，请先切换分支")
    tip = git(root, "for-each-ref", "--format=%(objectname)", ref)
    if tip and not OID.fullmatch(tip):
        raise ValueError("无法确认改进分支，请检查现场")
    if wt.exists():
        safe_tree(wt, unlink=True)
    git(root, "worktree", "remove", "--force", wt)
    if os.path.lexists(wt):
        raise ValueError("工作树未清理干净，已保留分支，请检查现场")
    if tip:
        git(root, "update-ref", "--no-deref", "-d", ref, tip)


def protected(name, opts):
    parts = name.replace("\\", "/").casefold().rstrip("/").split("/")
    for pattern in (*PROTECTED, *opts["protected_paths"]):
        if pattern in LICENSE_NAMES:
            if fnmatch.fnmatchcase(parts[-1], pattern.casefold()):
                return True
            continue
        pattern = pattern.replace("\\", "/").casefold()
        for i in range(1 if pattern == "hooks/**" else len(parts)):
            suffix = "/".join(parts[i:])
            if (fnmatch.fnmatchcase(suffix, pattern)
                    or pattern.endswith("/**") and suffix == pattern[:-3]):
                return True
    return False


def validate_path(wt, doc, opts, name, *, directory=False):
    if protected(name, opts):
        raise Violation(f"禁止修改受保护路径 {name}")
    try:
        path = fs_path(_path(wt, name))
        relative = PurePosixPath(name)
        scopes = [PurePosixPath(p.replace("\\", "/")) for p in doc["allowed_scope"]]
        allowed = any(relative.is_relative_to(p) or directory and p.is_relative_to(relative) for p in scopes)
    except ValueError as exc:
        raise Violation(str(exc)) from exc
    if name != path.relative_to(fs_path(wt)).as_posix() or not allowed:
        raise Violation(f"超出允许范围 {name}")
    if path.is_file() and path.lstat().st_nlink > 1:
        raise Tamper("发现硬链接，已停止并保留现场：" + redact(name))
    if path.is_file() and not opts["allow_binary"]:
        with path.open("rb") as stream:
            if any(b"\0" in block for block in iter(lambda: stream.read(65536), b"")):
                raise Violation("禁止改动二进制文件 " + name)


def scope(wt, doc, opts, base, end=None, *, limits=True):
    # 关闭重命名折叠，旧名按删除检查，新名按新增检查。-z 保留中文和空格。
    revs = [base, end] if end else ["--cached", base]
    args = ["diff", "--no-ext-diff", "--no-textconv", "--no-renames", "-z"]
    raw = git(wt, *args, "--raw", *revs, "--").split("\0")[:-1]
    names = {}
    for meta, name in zip(raw[::2], raw[1::2], strict=True):
        old, new, _, _, kind = meta[1:].split()
        validate_path(wt, doc, opts, name)
        if kind not in ("A", "M", "D") or not {old, new} <= {"000000", "100644", "100755"}:
            raise Violation("禁止改动链接、子模块或特殊文件 " + name)
        if kind == "D" and name not in [p.replace("\\", "/") for p in doc.get("allow_delete", [])]:
            if base == doc["baseline_head"] or git(
                    wt, "ls-tree", "-z", doc["baseline_head"], "--", ":(literal)" + name):
                raise Violation("计划未明确允许删除 " + name)
        names[name] = kind
    lines = 0
    for entry in git(wt, *args, "--numstat", *revs, "--").split("\0")[:-1]:
        added, deleted, name = entry.split("\t", 2)
        if "-" in (added, deleted):
            if not opts["allow_binary"]:
                raise Violation("禁止改动二进制文件 " + name)
        else:
            lines += int(added) + int(deleted)
    if limits and (len(names) > opts["max_files"] or lines > opts["max_lines"]):
        raise RoundLimit(f"超过单轮上限，改了 {len(names)} 个文件、{lines} 行")
    return dict(ok=True, files=names, lines=lines)


def final_diff(wt, doc, opts, commit):
    base = doc["baseline_head"]
    checked = scope(wt, doc, opts, base, commit, limits=False)
    diff = git(wt, "diff", "--no-ext-diff", "--no-textconv", base, commit, "--", raw=True)
    return checked, hashlib.sha256(diff).hexdigest(), diff.decode("utf8", "replace")


def commit(wt, title):
    safe_tree(wt)
    git(wt, "-c", "user.name=optiscout", "-c", "user.email=optiscout@localhost",
        "commit", "--quiet", "-m", title)
    return head(wt)
