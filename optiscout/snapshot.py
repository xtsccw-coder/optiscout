"""只保存内存中的内容摘要，不读取文件正文到状态、报告或事件。"""
import ctypes
import hashlib
import os
import stat
from pathlib import Path

from .common import check_path
from .privacy import redact
from .scan import SKIP, git
from .winutil import fs_path


def _unlink_readonly_win(path: Path, is_dir_reparse: bool):
    """Windows 下通过 FILE_FLAG_OPEN_REPARSE_POINT 摘除只读联接或只读硬链接，且恢复硬链接目标的只读属性。"""
    from ctypes import wintypes

    class _BasicInfo(ctypes.Structure):
        _fields_ = [
            ("CreationTime", ctypes.c_longlong),
            ("LastAccessTime", ctypes.c_longlong),
            ("LastWriteTime", ctypes.c_longlong),
            ("ChangeTime", ctypes.c_longlong),
            ("FileAttributes", wintypes.DWORD),
        ]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.GetFileInformationByHandleEx.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
    k32.GetFileInformationByHandleEx.restype = wintypes.BOOL
    k32.SetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
    k32.SetFileInformationByHandle.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.CloseHandle.restype = wintypes.BOOL

    def win_error(action):
        error = ctypes.WinError(ctypes.get_last_error())
        error.filename = redact(path)
        error.strerror = f"{action}：{error.strerror}"
        return error

    invalid = wintypes.HANDLE(-1).value
    # FILE_READ_ATTRIBUTES | FILE_WRITE_ATTRIBUTES，允许共享删除。
    # BACKUP_SEMANTICS | OPEN_REPARSE_POINT 只打开联接本身。
    handle = k32.CreateFileW(str(path), 0x0180, 0x7, None, 3, 0x02200000, None)
    if handle == invalid:
        raise win_error("无法打开只读链接句柄")
    restore_attrs = None
    primary = None
    try:
        basic = _BasicInfo()
        if not k32.GetFileInformationByHandleEx(handle, 0, ctypes.byref(basic), ctypes.sizeof(basic)):
            raise win_error("无法读取只读链接属性")
        orig_attrs = basic.FileAttributes
        if orig_attrs & stat.FILE_ATTRIBUTE_READONLY:
            updated = _BasicInfo(0, 0, 0, 0, (orig_attrs & ~stat.FILE_ATTRIBUTE_READONLY) or 0x80)
            if not k32.SetFileInformationByHandle(handle, 0, ctypes.byref(updated), ctypes.sizeof(updated)):
                raise win_error("无法临时解除只读链接属性")
            restore_attrs = orig_attrs
        if is_dir_reparse:
            path.rmdir()
            restore_attrs = None  # 联接已摘除。失败时仍通过原句柄恢复自身属性。
        else:
            path.unlink()
    except BaseException as exc:
        primary = exc
        raise
    finally:
        errors = []
        try:
            if restore_attrs is not None:
                restored = _BasicInfo(0, 0, 0, 0, restore_attrs)
                if not k32.SetFileInformationByHandle(handle, 0, ctypes.byref(restored), ctypes.sizeof(restored)):
                    errors.append(win_error("无法恢复链接只读属性，请检查原文件"))
        finally:
            if not k32.CloseHandle(handle):
                errors.append(win_error("无法关闭只读链接句柄"))
        if errors:
            failure = primary if primary is not None else errors.pop(0)
            for error in errors:
                failure.add_note(str(error))
            if primary is None:
                raise failure


class Tamper(RuntimeError):
    """检测到越界或无法确认文件边界，保留现场。"""


def reparse(info):
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def tree_entries(root, exclude=None):
    """先看目录项属性，绝不对重解析点递归或打开其目标。Windows 的 DirEntry 不提供可靠链接数。"""
    root = fs_path(root)
    exclude = fs_path(exclude) if exclude else None
    if reparse(root.lstat()):
        raise Tamper("工作树根目录被替换为链接，请保留现场")
    pending = [root]
    while pending:
        folder = pending.pop()
        with os.scandir(folder) as entries:
            for entry in entries:
                path = Path(entry.path)
                if path == exclude:
                    continue
                info = entry.stat(follow_symlinks=False)
                if not reparse(info):
                    info = path.lstat()
                yield path, info
                if not reparse(info) and stat.S_ISDIR(info.st_mode):
                    pending.append(path)


def safe_tree(root, *, unlink=False):
    """每次 Git 写入前重新检查整个工作树，包含被忽略的文件。仅显式清理可摘除链接。"""
    try:
        for path, info in tree_entries(root):
            if reparse(info) or (stat.S_ISREG(info.st_mode) and info.st_nlink > 1):
                if not unlink:
                    raise Tamper("工作树含链接或重解析点，已停止并保留现场：" +
                                 redact(path.relative_to(fs_path(root)).as_posix()))
                is_dir_reparse = bool(reparse(info) and getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_DIRECTORY)
                if os.name == "nt" and getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_READONLY:
                    _unlink_readonly_win(path, is_dir_reparse)
                elif is_dir_reparse:
                    path.rmdir()
                else:
                    path.unlink()
            elif not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
                raise Tamper("工作树含特殊文件，已停止并保留现场：" + redact(path))
    except OSError as exc:
        detail = "；".join([str(exc), *getattr(exc, "__notes__", ())])
        raise Tamper("无法安全检查工作树，已停止并保留现场：" + redact(detail)) from exc


def strict_snapshot(root, exclude=None, *, metadata_only=False, protected=()):
    """写入阶段也检查忽略文件、Git 元数据、权限和链接本身，不跟随链接。"""
    root = fs_path(root)
    files = {}
    for path, info in tree_entries(root, exclude):
        mode = info.st_mode
        name = path.relative_to(root).as_posix()
        if reparse(info):
            target = os.readlink(path) if stat.S_ISLNK(mode) or path.is_junction() else None
            value = ("link", target, getattr(info, "st_reparse_tag", 0))
        elif stat.S_ISDIR(mode):
            name += "/"
            value = ("dir", mode)
        elif stat.S_ISREG(mode):
            if metadata_only and name not in protected and not (
                    name.startswith(".git/") and not name.startswith(".git/objects/")):
                value = (mode, info.st_nlink, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino)
            else:
                with path.open("rb") as stream:
                    value = (mode, info.st_nlink, hashlib.file_digest(stream, "sha256").hexdigest())
        else:
            value = ("special", mode)
        files[name] = value
    return {"git_status": None, "files": files}


def snapshot_target(root: Path, exclude: Path | None = None, *, metadata_only=False) -> dict:
    root = check_path(Path(root).resolve())
    exclude = Path(exclude).resolve() if exclude else None
    if not root.is_dir():
        return {"git_status": None, "files": {}}
    specs = ["."]
    if exclude and exclude.is_relative_to(root):
        specs.append(":(exclude,literal)" + exclude.relative_to(root).as_posix())
    status = None
    if git(root, "rev-parse", "--is-inside-work-tree") == "true":
        status = git(root, "status", "--porcelain", "--untracked-files=all",
                     "--ignore-submodules=all", "--", *specs)
    files = {}

    def fail(error):
        raise error

    for base, dirs, names in os.walk(root, onerror=fail):
        parent = Path(base)
        dirs[:] = [name for name in dirs if name.casefold() not in SKIP
                   and not (parent/name).is_symlink() and not (parent/name).is_junction()
                   and parent/name != exclude and not (parent/name/"pyvenv.cfg").is_file()]
        for name in names:
            path = parent / name
            if name.lower() == ".git" or path.is_symlink() or not path.is_file():
                continue
            if metadata_only:
                info = path.stat()
                files[path.relative_to(root).as_posix()] = (info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino)
                continue
            with path.open("rb") as stream:
                size = os.fstat(stream.fileno()).st_size
                checksum = hashlib.file_digest(stream, "sha256").hexdigest()
            files[path.relative_to(root).as_posix()] = {"size": size, "sha256": checksum}
    return {"git_status": status, "files": files}


def diff_snapshots(before: dict, after: dict) -> dict:
    old, new = before["files"], after["files"]

    def paths(values):
        return sorted(redact(p).replace("\r", " ").replace("\n", " ") for p in values)

    added = paths(new.keys() - old.keys())
    deleted = paths(old.keys() - new.keys())
    modified = paths(k for k in old.keys() & new.keys() if old[k] != new[k])
    status = before["git_status"] != after["git_status"]
    return dict(changed=bool(status or added or deleted or modified), git_status_changed=status,
                added=added, deleted=deleted, modified=modified)
