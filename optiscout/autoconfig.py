"""零配置本机环境自动探测与默认 config.local.json 生成。

严格区分“探测到工具”与“允许自动选用”：
- 默认自动配置仅允许选用 `codex_exec` 与 `antigravity`；
- `claude` 与 `magpie` 仅做存在/监听探测提示，默认绝不自动写入角色分工（避免消耗 Claude 额度或误走本地网关）；
- 仅做文件存在性检查、Google LLC 签名校验与本机监听端口表只读查询，绝不触碰凭据、绝不执行 claude、绝不联网。
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from .backends import google_signed
from .common import ROOT, VERSION, check_path, local_config_path, save
from .privacy import redact
from .winutil import find_codex, listening

AUTO_SELECT_PRIORITY = ("codex_exec", "antigravity")
DETECT_ONLY_BACKENDS = ("claude", "magpie")
MISSING_GUIDE = (
    "未探测到允许自动选用的本机后端（Codex CLI 或通过签名的 Antigravity agy.exe）。"
    "请安装其中任一工具后运行 `optiscout init`，或手动编辑 config.local.json 显式配置其他后端；"
    "也可直接加 `--offline` 体验离线演示。"
)


def portable_path(path: str) -> str:
    if not path:
        return ""
    try:
        rel = Path(path).resolve().relative_to(Path.home().resolve())
        return "~/" + rel.as_posix()
    except (ValueError, OSError):
        return str(path)


def find_agy() -> str:
    # 与实际启动条件一致。其他平台上即使有同名命令也不能验证 Windows 签名。
    if os.name != "nt":
        return ""
    for name in ("agy.exe", "agy"):
        found = shutil.which(name)
        if found:
            return found
    candidates = []
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        candidates.append(Path(local_app) / "agy" / "bin" / "agy.exe")
    candidates.append(Path.home() / "AppData" / "Local" / "agy" / "bin" / "agy.exe")
    for path in candidates:
        if path.is_file():
            return str(path)
    return ""


def find_claude() -> str:
    """只检查可执行文件是否存在，严禁启动或调用 claude。"""
    found = shutil.which("claude")
    if found:
        return found
    candidates = [Path.home() / ".local" / "bin" / "claude.exe"]
    appdata = os.environ.get("APPDATA")
    if appdata:
        candidates.append(Path(appdata) / "npm" / "claude.cmd")
    for path in candidates:
        if path.is_file():
            return str(path)
    return ""


def find_gh() -> str:
    return shutil.which("gh") or ""


def antigravity_stamp_path() -> str:
    if (Path.home() / ".gosanke").is_dir():
        return "~/.gosanke/antigravity-last-call.txt"
    return "~/.optiscout/antigravity-last-call.txt"


def detect_environment(*, check_signature: bool = True, magpie_port: int = 3425) -> dict:
    codex_exe = find_codex()
    agy_exe = find_agy()
    agy_signed = bool(agy_exe and check_signature and google_signed(agy_exe))
    if not agy_exe:
        agy_info = "未找到 agy.exe" if os.name == "nt" else "仅支持在 Windows 上验证并使用 agy.exe"
    elif not check_signature:
        agy_info = "找到 agy.exe，未检查签名，不能自动选用"
    elif agy_signed:
        agy_info = "已找到 agy.exe 且 Google LLC 签名有效"
    else:
        agy_info = "找到 agy.exe 但未通过 Google LLC 签名校验"
    claude_exe = find_claude()
    magpie_online = listening("127.0.0.1", magpie_port)
    gh_exe = find_gh()
    return {
        "codex_exec": {
            "available": bool(codex_exe),
            "auto_selectable": True,
            "exe": codex_exe,
            "info": "已动态定位 Codex CLI" if codex_exe else "未找到 codex.exe",
        },
        "antigravity": {
            "available": bool(agy_exe and agy_signed),
            "auto_selectable": True,
            "exe": agy_exe,
            "signed": agy_signed,
            "stamp_file": antigravity_stamp_path(),
            "info": agy_info,
        },
        "claude": {
            "available": bool(claude_exe),
            "auto_selectable": False,
            "exe": claude_exe,
            "info": "已探测到 claude（默认不自动选用，需手动配置）" if claude_exe else "未找到 claude",
        },
        "magpie": {
            "available": bool(magpie_online),
            "auto_selectable": False,
            "base_url": f"http://127.0.0.1:{magpie_port}",
            "info": (
                f"本机端口 {magpie_port} 正在监听（默认不自动选用，需手动配置）"
                if magpie_online
                else f"本机端口 {magpie_port} 未监听"
            ),
        },
        "gh": {
            "available": bool(gh_exe),
            "auto_selectable": False,
            "exe": gh_exe,
            "info": "已找到 GitHub CLI（搜索限额更高）" if gh_exe else "未安装 gh，GitHub 搜索将自动走匿名接口",
        },
    }


def _pick_roles(selectable: list[str]) -> dict[str, str]:
    avail = set(selectable)
    if {"codex_exec", "antigravity"} <= avail:
        primary, secondary = "codex_exec", "antigravity"
    else:
        primary = secondary = selectable[0]
    return {
        "analyst": primary,
        "scout": secondary,
        "judge": secondary,
        "planner": primary,
        "executor": primary,
        "reviewer": secondary,
    }


def build_local_config(detected: dict) -> tuple[dict | None, dict]:
    selectable = [
        name
        for name in AUTO_SELECT_PRIORITY
        if detected.get(name, {}).get("available") and detected.get(name, {}).get("auto_selectable", True)
    ]
    detected_only = [name for name in DETECT_ONLY_BACKENDS if detected.get(name, {}).get("available")]
    if not selectable:
        extra = f"（另探测到 {'、'.join(detected_only)}，但默认不自动选用以避免意外消耗额度）" if detected_only else ""
        return None, {
            "available": [],
            "detected_only": detected_only,
            "roles": None,
            "summary": "未探测到可自动选用的本机后端",
            "missing_hint": MISSING_GUIDE + extra,
        }
    roles = _pick_roles(selectable)
    backends: dict[str, dict] = {}
    if detected.get("codex_exec", {}).get("available"):
        backends["codex_exec"] = {"exe": "auto", "sandbox": "danger-full-access"}
    if detected.get("antigravity", {}).get("available"):
        backends["antigravity"] = {
            "exe": portable_path(detected["antigravity"]["exe"]),
            "stamp_file": detected["antigravity"]["stamp_file"],
        }

    patch = {"roles": roles, "backends": backends}
    summary = (
        f"分析={roles['analyst']}，侦察/评审={roles['judge']}"
        + ("" if detected.get("gh", {}).get("available") else "（未装 gh，将走 GitHub 匿名接口）")
    )
    return patch, {
        "available": selectable,
        "detected_only": detected_only,
        "roles": roles,
        "summary": summary,
        "missing_hint": "",
    }


def _save_exclusive(path: Path, **fields) -> bool:
    """非 --force 模式下使用内核级 O_CREAT|O_EXCL 独占创建，写全字节并在异常时清理半成品。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = (json.dumps(dict(fields, schema_version=VERSION), ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(str(path), flags, 0o600)
    except FileExistsError:
        return False
    completed = False
    try:
        view = memoryview(payload)
        written = 0
        while written < len(payload):
            n = os.write(fd, view[written:])
            if n <= 0:
                raise OSError("配置文件写入未完成")
            written += n
        try:
            os.fsync(fd)
        except OSError:
            pass
        completed = True
    finally:
        os.close(fd)
        if not completed:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
    return True


def ensure_local_config(path: Path | None = None, *, force: bool = False, check_signature: bool = True) -> dict:
    target = check_path(Path(path).resolve()) if path is not None else local_config_path(ROOT)
    existed_before = target.is_file()
    if existed_before and not force:
        return {
            "created": False,
            "existed_before": True,
            "path": str(target),
            "available": None,
            "detected_only": None,
            "roles": None,
            "detected": None,
            "summary": "已存在本机配置，保留未覆盖",
            "missing_hint": "",
        }
    detected = detect_environment(check_signature=check_signature)
    patch, meta = build_local_config(detected)
    created = False
    summary = meta["summary"]
    if patch is not None:
        if force:
            save(target, **patch)
            created = True
        else:
            created = _save_exclusive(target, **patch)
            if not created:
                existed_before = True
                summary = "探测期间另一进程已创建配置，保留原配置未覆盖"
    safe_detected = {
        k: {
            "available": v["available"],
            "auto_selectable": bool(v.get("auto_selectable", False)),
            "info": redact(v["info"]),
        }
        for k, v in detected.items()
    }
    return {
        "created": created,
        "existed_before": existed_before,
        "path": str(target),
        "available": meta["available"],
        "detected_only": meta["detected_only"],
        "roles": meta["roles"],
        "detected": safe_detected,
        "summary": summary,
        "missing_hint": meta["missing_hint"],
    }
