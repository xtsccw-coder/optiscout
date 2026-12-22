"""Windows 相关的小工具：带超时的子进程（超时杀整棵进程树）、命名互斥和签名检查。"""
from __future__ import annotations

import ctypes
import os
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
import re
import shutil


CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def fs_path(path: Path) -> Path:
    """对已定位的目录使用 Windows 扩展路径，子文件也可超过 MAX_PATH。"""
    if os.name != "nt" or not path.is_absolute() or str(path).startswith("\\\\?\\"):
        return path
    name = str(path)
    return Path("\\\\?\\UNC\\" + name[2:] if name.startswith("\\\\") else "\\\\?\\" + name)


def expand(p: str | os.PathLike | None) -> str:
    """展开 ~ 和 %VAR%。空值原样返回。"""
    if not p:
        return ""
    return os.path.expandvars(os.path.expanduser(str(p)))


def decode(b: bytes | None) -> str:
    if not b:
        return ""
    # PowerShell 5.1 的个别错误行使用系统代码页，不能影响其余 UTF-8 行。
    lines = []
    for line in b.splitlines(keepends=True):
        try:
            lines.append(line.decode("utf-8"))
        except UnicodeDecodeError:
            lines.append(line.decode("gbk", errors="replace"))
    return "".join(lines)


@dataclass
class ProcResult:
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool
    elapsed: float
    stdout_bytes: bytes = b""


def kill_tree(pid: int) -> None:
    if os.name != "nt":
        try:
            os.killpg(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        return
    subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True,
                   creationflags=CREATE_NO_WINDOW)


def run_process(cmd: list[str] | str, *, cwd: str | None = None, env: dict | None = None,
                input_text: str | None = None, timeout: float | None = None) -> ProcResult:
    """运行子进程，stdin 以 UTF-8 字节写入，stdout/stderr 按 UTF-8 解码；超时就杀整棵进程树。"""
    start = time.monotonic()
    p = subprocess.Popen(cmd, cwd=cwd, env=env,
                         stdin=subprocess.PIPE if input_text is not None else subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         creationflags=CREATE_NO_WINDOW, start_new_session=os.name != "nt")
    data = input_text.encode("utf-8") if input_text is not None else None
    timed_out = False
    try:
        out, err = p.communicate(input=data, timeout=timeout)
    except KeyboardInterrupt:
        kill_tree(p.pid)
        p.wait(timeout=10)
        raise
    except subprocess.TimeoutExpired:
        timed_out = True
        kill_tree(p.pid)
        try:
            out, err = p.communicate(timeout=30)
        except Exception:  # noqa: BLE001 孙进程还占着管道时宁可丢掉输出
            out, err = b"", b""
    return ProcResult(-1 if timed_out else p.returncode, decode(out), decode(err), timed_out,
                      time.monotonic() - start, out)


class NamedMutex:
    """跨进程命名互斥量。持有它的进程崩溃时系统会自动释放（WAIT_ABANDONED 也算拿到）。只能在同一个线程里 acquire/release。"""

    def __init__(self, name: str):
        k32 = ctypes.windll.kernel32
        k32.CreateMutexW.restype = ctypes.c_void_p
        k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        k32.WaitForSingleObject.restype = ctypes.c_ulong
        k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        k32.ReleaseMutex.argtypes = [ctypes.c_void_p]
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        self.k32 = k32
        self.h = k32.CreateMutexW(None, False, name)
        if not self.h:
            raise OSError(f"创建互斥量失败：{name}")
        self.held = False

    def acquire(self, timeout_sec: float) -> bool:
        deadline = time.monotonic() + timeout_sec
        while True:
            remaining = max(0, deadline - time.monotonic())
            result = self.k32.WaitForSingleObject(self.h, int(min(.5, remaining) * 1000))
            if result in (0, 0x80):
                self.held = True
                return True
            if result != 0x102 or time.monotonic() >= deadline:
                return False

    def release(self) -> None:
        if self.held:
            self.k32.ReleaseMutex(self.h)
            self.held = False

    def close(self) -> None:
        self.release()
        if self.h:
            self.k32.CloseHandle(self.h)
            self.h = None


def authenticode(path: str) -> tuple[str, str]:
    """返回（签名状态, 签名者）。Valid 才算有效签名。"""
    ps = ("$s = Get-AuthenticodeSignature -LiteralPath $env:OPTISCOUT_FILE; "
          "[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
          "Write-Output (\"{0}|{1}\" -f $s.Status, $s.SignerCertificate.Subject)")
    try:
        r = run_process(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                        timeout=60, env=dict(os.environ, OPTISCOUT_FILE=path))
        status, _, subject = r.stdout.strip().partition("|")
        return (status.strip(), subject.strip()) if r.returncode == 0 else ("Error", "")
    except OSError:
        return "Error", ""


def find_codex():
    found = shutil.which("codex")
    if found or os.name != "nt":
        return found or ""
    base = Path(os.environ.get("ProgramFiles", "")) / "WindowsApps"
    candidates = list(base.glob("OpenAI.Codex_*/app/resources/codex.exe"))
    if not candidates:
        # 商店目录可能禁止枚举，从本机应用登记信息定位当前安装位置。
        try:
            result = run_process(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                                  "Get-AppxPackage -Name OpenAI.Codex | Select-Object -ExpandProperty InstallLocation"],
                                 timeout=10)
        except OSError:
            return ""  # 没有 PowerShell 就当作没找到，不影响查看其他模型
        candidates = [Path(line.strip()) / "app/resources/codex.exe"
                      for line in result.stdout.splitlines() if line.strip()]

    def version(path):
        package = path.parents[2].name.split("_")
        numbers = tuple(map(int, re.findall(r"\d+", package[1]))) if len(package) > 1 else ()
        return numbers, path.stat().st_mtime

    return str(max((p for p in candidates if p.is_file()), key=version, default=""))


def listening(host, port):
    """只读本机套接字表，不连接端口，也不发送探测请求。"""
    addresses = {"127.0.0.1", "[::1]"} if host == "localhost" else {f"[{host}]" if ":" in host else host}
    addresses.add("[::]")
    if ":" not in host:
        addresses.add("0.0.0.0")
    if os.name == "nt":
        try:
            output = run_process(["netstat", "-an"], timeout=5).stdout
        except OSError:
            return False
        for line in output.splitlines():
            fields = line.split()
            if len(fields) >= 4 and fields[0] == "TCP" and fields[3] == "LISTENING" and fields[1] in {
                    f"{addr}:{port}" for addr in addresses}:
                return True
    elif shutil.which("ss"):
        output = run_process(["ss", "-H", "-ltn"], timeout=5).stdout
        return any(len(parts) >= 4 and parts[3] in {f"{addr}:{port}" for addr in addresses}
                   for parts in map(str.split, output.splitlines()))
    return False


def launch_gateway(path):
    if os.name != "nt":
        raise ValueError("网关启动器仅支持 Windows")
    run_process(["explorer.exe", str(path)], timeout=10)
