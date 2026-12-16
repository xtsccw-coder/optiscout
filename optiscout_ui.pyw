"""双击打开优化侦察面板（pythonw 运行，无控制台黑窗）。异常与非零退出均写入脱敏日志 ~/.optiscout/panel-error.log。"""
import io
import os
import sys
import traceback
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def _write_error_log(text: str, *, exc_type: str = "Error", code=None) -> None:
    try:
        from optiscout.privacy import redact
        safe = redact(text)
    except Exception:
        # N5：脱敏模块不可用时绝不落未经处理的原始异常正文，仅记固定元数据提示
        safe = f"脱敏模块不可用，已省略原始错误正文（类型={exc_type}，退出码={code if code is not None else '未知'}）"
    stamp = datetime.now().isoformat(timespec="seconds")
    entry = f"[{stamp}]\n{safe.rstrip()}\n\n"
    for target in (Path.home() / ".optiscout" / "panel-error.log", Path(os.environ.get("TEMP", ".")) / "optiscout-panel-error.log"):
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("a", encoding="utf-8") as stream:
                stream.write(entry)
            return
        except OSError:
            continue


def launch(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    buf = io.StringIO()
    old_out, old_err = sys.stdout, sys.stderr
    if sys.stdout is None:
        sys.stdout = io.StringIO()
    if sys.stderr is None:
        sys.stderr = buf
    try:
        from optiscout.cli import main

        rc = main(["web", *args])
        if rc != 0:
            detail = buf.getvalue().strip() or f"optiscout web 返回非零退出码 {rc}"
            _write_error_log(f"退出码：{rc}\n{detail}", exc_type="NonZeroExit", code=rc)
        return int(rc) if isinstance(rc, int) else 1
    except SystemExit as exc:
        code = exc.code
        if code not in (None, 0):
            detail = buf.getvalue().strip() or str(code)
            _write_error_log(f"SystemExit：{code}\n{detail}", exc_type="SystemExit", code=code)
        raise
    except BaseException as exc:  # noqa: BLE001 - 无控制台，落盘脱敏日志
        _write_error_log(traceback.format_exc(), exc_type=type(exc).__name__, code=1)
        return 1
    finally:
        sys.stdout, sys.stderr = old_out, old_err


if __name__ == "__main__":
    sys.exit(launch())
