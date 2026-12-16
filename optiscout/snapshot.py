"""只保存内存中的内容摘要，不读取文件正文到状态、报告或事件。"""
import hashlib
import os
from pathlib import Path

from .common import check_path
from .privacy import redact
from .scan import SKIP, git


def snapshot_target(root: Path, exclude: Path | None = None) -> dict:
    root = check_path(Path(root).resolve())
    exclude = Path(exclude).resolve() if exclude else None
    if not root.is_dir():
        return {"git_status": None, "files": {}}
    specs = ["."]
    if exclude and exclude.is_relative_to(root):
        specs.append(":(exclude,literal)" + exclude.relative_to(root).as_posix())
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
