"""Conservative non-Git workflow. Only approved regular UTF-8 files may be replaced."""
from __future__ import annotations

import difflib
import hashlib
import os
from pathlib import Path
import tempfile

from . import edits
from .backends import Backend
from .common import check_path, prompt, read, resolve_role, save, validate_improve_roles
from .evidence import directory, plain
from .improve import review_data, settings
from .plan import _path, verify_plan_approval
from .privacy import redact, safe_data
from .scan import files
from .snapshot import safe_tree, strict_snapshot
from .winutil import run_process
from .worktree import local_env, validate_path


def sha(data):
    return hashlib.sha256(data).hexdigest()


def diff_rows(before, after):
    rows = []
    for name, text in after.items():
        old = before[name]
        lines = list(difflib.unified_diff(old.splitlines(True), text.splitlines(True),
                                           fromfile="a/" + name, tofile="b/" + name))
        # Keep the last deletion and addition on separate rows, even without a final LF.
        diff = "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
                       for line in lines)
        rows.append(dict(file=name, diff=redact(diff),
                         added=sum(line.startswith("+") for line in lines[2:]),
                         deleted=sum(line.startswith("-") for line in lines[2:])))
    return rows


def preview(folder, doc, cfg, evidence):
    """Only display a diff of the exact bytes that apply() can still deliver."""
    root = Path(evidence["target"]).resolve()
    proposed = plain(directory(folder, doc["id"]) / "proposed")
    before, after = {}, {}
    for name, checks in evidence["changes"].items():
        if name not in doc["files"]:
            raise ValueError("变更不在批准清单中")
        validate_path(root, doc, settings(cfg), name)
        old = plain(_path(root, name)).read_bytes()
        new = plain(_path(proposed, name)).read_bytes()
        if sha(old) != checks["before"] or sha(new) != checks["after"]:
            raise ValueError("原文件或试改副本已变化，请重新试改")
        before[name], after[name] = old.decode("utf8"), new.decode("utf8")
    diffs = diff_rows(before, after)
    if not diffs or diffs != evidence["diffs"]:
        raise ValueError("改动预览与试改副本不一致，请重新试改")
    return diffs


def run(folder, doc, cfg, offline):
    ok, reason = verify_plan_approval(folder, doc["id"])
    if not ok:
        raise ValueError(reason)
    root = check_path(Path(read(folder / "state.json")["target"]).resolve())
    if root.is_relative_to(folder) or folder.is_relative_to(root) or (root / ".git").exists():
        raise ValueError("普通文件夹与记录目录必须分开，且不能包含 Git 元数据")
    if doc.get("metric") or doc.get("comparison") or doc.get("allow_delete"):
        raise ValueError("普通文件夹模式只支持文本替换与验证。复杂测量或删除请在 Git 仓库中进行。")
    mode = validate_improve_roles(cfg, allow_fake=True)
    if offline and mode != "simulated":
        raise ValueError("离线记录不能转为联网试改")
    path = directory(folder, doc["id"])
    path.mkdir(parents=True, exist_ok=False)
    opts = settings(cfg)
    original = edits.editable(root, doc, opts)
    before = {k: sha(v.encode()) for k, v in original.items()}
    checks = []
    with tempfile.TemporaryDirectory(dir=path, prefix="copy-") as name:
        wt = Path(name)
        total = 0
        for rel, _ in files(root, cfg["max_file_bytes"], None):
            data = _path(root, rel).read_bytes()
            total += len(data)
            if total > 128 * 1024 * 1024:
                raise ValueError("项目副本超过 128 MiB，请缩小目录范围")
            target = _path(wt, rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        if edits.editable(wt, doc, opts) != original:
            raise ValueError("试改副本与获批原文不一致")
        def ask(role, message):
            backend, options = resolve_role(cfg, role)
            client = Backend(backend, options, path / "calls")
            client.json_repair_retry = False
            snap = strict_snapshot(wt)
            answer = client.call(message, cwd=wt, role=role, mode="read", timeout=cfg["timeout"], expect_json=True)
            if snap != strict_snapshot(wt) or not answer.ok:
                raise ValueError(answer.error or "只读调用修改了试改副本")
            return answer.data
        edited = edits.replacements(original, ask("executor", edits.edit_request(doc["goal"], original)), opts)
        for rel, text in edited.items():
            edits.replace_file(_path(wt, rel), text.encode(), before[rel])
        for cmd in doc["verify_commands"]:
            snap = strict_snapshot(wt)
            argv = [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/s", "/c", cmd] if os.name == "nt" else ["/bin/sh", "-c", cmd]
            with tempfile.TemporaryDirectory(dir=path) as cache:
                proc = run_process(argv, cwd=wt, env=local_env(cache), timeout=opts["command_timeout"])
            safe_tree(wt)
            if proc.returncode or proc.timed_out or snap != strict_snapshot(wt):
                raise ValueError("验证失败或改动了试改副本，未写入原项目")
            checks.append(dict(command=cmd, ok=True, seconds=proc.elapsed, summary=redact(proc.stdout)[-1200:]))
        diffs = diff_rows(original, edited)
        review = review_data(ask("reviewer", prompt("reviewer", safe_data(
            dict(plan=doc, diff=diffs, verification=checks)))))
        if review["verdict"] != "pass":
            raise ValueError("独立复核未通过，原项目未变动")
        changes = {}
        for rel, text in edited.items():
            changes[rel] = dict(before=before[rel], after=sha(text.encode()))
            stage = _path(path / "proposed", rel)
            stage.parent.mkdir(parents=True, exist_ok=True)
            stage.write_bytes(text.encode())
        approved = dict(status="done", plan_id=doc["id"], target=str(root), changes=changes,
                        content_digest=doc["content_digest"], diffs=diffs, checks=checks,
                        review=review, review_mode=mode, workspace_mode="local_backup_copy")
        save(path / "folder-result.json", **approved)
        return approved


def apply(folder, doc, cfg, evidence, *, rollback=False):
    """Check every file before the first write. Restore prior writes on an exception."""
    root = check_path(Path(evidence["target"]).resolve())
    if root.is_relative_to(folder) or folder.is_relative_to(root) or (root / ".git").exists():
        raise ValueError("目录边界已变化")
    path = directory(folder, doc["id"])
    proposed = plain(path / "proposed")
    backup = plain(path / "backup")
    if not rollback:
        ok, reason = verify_plan_approval(folder, doc["id"])
        if not ok:
            raise ValueError(reason)
    if evidence["status"] != ("applied" if rollback else "done"):
        raise ValueError("当前状态不支持此操作")
    source = backup if rollback else proposed
    previous, desired = ("after", "before") if rollback else ("before", "after")
    pending = []
    for name, checks in evidence["changes"].items():
        if name not in doc["files"]:
            raise ValueError("变更不在批准清单中")
        validate_path(root, doc, settings(cfg), name)
        target = _path(root, name)
        raw = target.read_bytes()
        other = _path(source, name).read_bytes()
        if (sha(raw) != checks[previous] or sha(other) != checks[desired]
                or target.stat().st_nlink != 1):
            raise ValueError("文件已被修改，未覆盖任何内容")
        pending.append((name, raw, other))
    if not rollback:
        backup.mkdir(exist_ok=False)
        for name, raw, _ in pending:
            saved = _path(backup, name)
            saved.parent.mkdir(parents=True, exist_ok=True)
            saved.write_bytes(raw)
    replaced = []
    try:
        for name, raw, other in pending:
            edits.replace_file(_path(root, name), other, sha(raw))
            replaced.append((name, raw, other))
        updated = dict(evidence, status="rolled_back" if rollback else "applied")
        updated.pop("schema_version", None)
        save(path / "folder-result.json", **updated)
    except Exception:
        for name, raw, other in reversed(replaced):
            edits.replace_file(_path(root, name), raw, sha(other))
        raise
    return updated
