"""Cancellable desktop jobs. Payloads travel over stdin, never command-line arguments."""
from __future__ import annotations

import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import threading

from .common import ROOT, read, save
from .privacy import redact
from .winutil import CREATE_NO_WINDOW


def execute(task):
    from . import folder_fix
    from .improve import improve
    from .pipeline import Pipeline, RunOptions
    from .plan import _digest, _load, approve_plan
    folder, cfg = Path(task["folder"]), task["config"]
    if task["action"] == "analyze":
        opts = RunOptions(command="run", run_dir=str(folder), **task["options"])
        pipe = Pipeline(opts, cfg)
        pipe.execute()
        return {"status": "done"}
    pid = task["doc"]["id"]
    saved, _, md = _load(folder, pid)
    if _digest(saved, md) != task["doc"]["content_digest"]:
        raise ValueError("方案已变化，拒绝批准")
    doc = approve_plan(folder, pid)
    if doc["content_digest"] != task["doc"]["content_digest"]:
        raise ValueError("方案已经变化，请重新生成并确认")
    if task["mode"] == "local_backup_copy":
        return folder_fix.run(folder, doc, cfg, task["offline"])
    result = improve(folder, pid, cfg=cfg, offline=task["offline"])
    if result["status"] != "done":
        raise ValueError(result["summary"])
    return {"status": "done"}


class Job:
    def __init__(self, task):
        self.id = secrets.token_hex(16)
        self.folder = Path(task["folder"])
        self.action = task["action"]
        self.plan_id = task.get("doc", {}).get("id")
        self.status, self.message = "running", ""
        self.lock = threading.Lock()
        self.finished = threading.Event()
        # -I ignores Python environment injection and the target's working directory.
        bootstrap = ("import sys,runpy;sys.path.insert(0,sys.argv[1]);"
                     "runpy.run_module('optiscout.jobs',run_name='__main__')")
        self.process = subprocess.Popen(
            [sys.executable, "-I", "-B", "-X", "utf8", "-c", bootstrap, str(Path(__file__).resolve().parents[1])],
            cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=CREATE_NO_WINDOW, start_new_session=os.name != "nt")
        self.windows = None
        if os.name == "nt":
            from .job_control import WindowsJob
            try:
                self.windows = WindowsJob(self.process)
            except OSError:
                self.process.kill()
                self.process.communicate()
                raise
        self.thread = threading.Thread(target=self._wait, args=(json.dumps(task).encode(),), daemon=True)
        self.thread.start()

    def _wait(self, data):
        try:
            raw, _ = self.process.communicate(data)
            reply = json.loads(raw)
            if self.process.returncode or reply.get("status") != "done":
                raise ValueError(reply.get("error") or "执行中断，请查看记录")
            status, message = "done", "已完成"
        except Exception as exc:
            status, message = "failed", redact(exc)[:400]
        with self.lock:
            if self.status == "cancelling":
                status, message = "cancelled", "已取消"
                try:
                    path = self.folder / ("state.json" if self.action == "analyze" else "cancelled.json")
                    state = read(path) if path.exists() else {}
                    state.pop("schema_version", None)
                    state.update(status=status, incomplete=True, job_id=self.id)
                    if self.action == "analyze":
                        for row in state.get("stages", {}).values():
                            if row.get("status") == "running":
                                row["status"] = status
                    save(path, **state)
                except (OSError, ValueError):
                    message = "已停止，取消状态未能写入磁盘"
            self.status, self.message = status, message
            if self.windows:
                self.windows.close()
            self.finished.set()

    def cancel(self):
        with self.lock:
            if self.status == "running" and self.process.poll() is None:
                self.status = "cancelling"
                if self.windows:
                    self.windows.terminate()
                else:
                    try:
                        os.killpg(self.process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
        self.finished.wait(12)
        return self.view()

    def view(self):
        stages = {"scan": ("扫描项目", 15), "scout": ("查找公开参考", 50), "report": ("生成报告", 85),
                  "fix": ("在副本中试改并验证", 45)}
        stage = "fix" if self.action == "fix" else "scan"
        if self.action == "analyze":
            try:
                stage = read(self.folder / "state.json").get("current_stage") or stage
            except (ValueError, OSError):
                pass
        label, percent = stages.get(stage, ("准备中", 0))
        return dict(job_id=self.id, run_id=self.folder.name, run_dir=str(self.folder), status=self.status,
                    stage_code=stage, stage_label_zh=label, progress_pct=100 if self.status == "done" else percent,
                    detail_zh=self.message or label)


if __name__ == "__main__":
    try:
        result = execute(json.load(sys.stdin.buffer))
        print(json.dumps({"status": result["status"]}))
    except Exception as error:
        print(json.dumps({"status": "failed", "error": redact(error)[:400]}))
        sys.exit(1)
