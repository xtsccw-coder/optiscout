"""Windows 桌面版的私有管道。会话令牌仅通过原生管道交付。"""
from __future__ import annotations

import json
import subprocess
import sys
import threading
from pathlib import Path

from .common import ROOT, check_path, config
from .pipeline import new_run
from .desktop_api import new_token
from .privacy import redact
from .webui import PanelServer
from .winutil import CREATE_NO_WINDOW


def send(**data):
    print(json.dumps(data, ensure_ascii=True), flush=True)


def request(line: str, base: Path = ROOT) -> tuple[str, Path, list[str]]:
    # 文件夹只能来自本机选择器或 EXE 的拖放参数。管道不接受命令行或任意选项。
    mode, sep, value = line.partition("\t")
    if mode == "sample" and not sep:
        target = base / "tests/fixtures/sample_project"
        flags = ["--offline", "--config", str(base / "tests/fixtures/fake.json")]
    elif mode in {"preview", "analyze"} and sep and Path(value).is_absolute():
        target = Path(value)
        flags = ["--dry-run"] if mode == "preview" else []
    else:
        raise ValueError("无法识别操作，请重新选择项目。")
    target = check_path(target.resolve(strict=True))
    if not target.is_dir():
        raise ValueError("请选择项目文件夹。")
    return mode, target, flags


def run(line, cfg):
    mode, target, flags = request(line)
    folder = new_run(cfg, target)
    send(event="started", id=folder.name, mode=mode)
    try:
        proc = subprocess.run(
            [sys.executable, "-I", "-B", "-X", "utf8", "-c",
             "import sys;sys.path.insert(0,sys.argv.pop(1));from optiscout.cli import main;sys.exit(main())",
             str(Path(__file__).resolve().parents[1]), "run", str(target),
             "--run-dir", str(folder), "--json", *flags],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=CREATE_NO_WINDOW, cwd=ROOT)
        try:
            result = json.loads(proc.stdout)
        except ValueError:
            raise RuntimeError("检查进程意外退出，请检查安装文件是否完整。") from None
        error = result.get("error") or {}
        if proc.returncode or not result.get("ok"):
            raise RuntimeError(error.get("message") or "未完成检查，请查看运行日志。")
        send(event="done", id=folder.name, mode=mode)
    finally:
        # 例如没有可用模型时，首次探测可能在写入记录前就停止。
        try:
            folder.rmdir()
        except OSError:
            pass


def main():
    try:
        local = Path.home() / ".optiscout/config.local.json"
        cfg = config(local if local.is_file() else ROOT / "config.default.json")
        token = new_token()
        server = PanelServer(("127.0.0.1", 0), cfg, desktop_token=token)
    except Exception as exc:
        send(event="error", message=redact(str(exc))[:500])
        return 1
    with server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            send(event="ready", port=server.server_port, session_token=token)
            for line in sys.stdin:
                try:
                    run(line.rstrip("\r\n"), server.desktop_api.cfg)
                except Exception as exc:
                    send(event="error", message=redact(str(exc))[:500])
        finally:
            server.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
