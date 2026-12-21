"""One approved baseline, with project-local Python hotspots for simple script commands."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shlex
import sys
import tempfile

from .privacy import redact
from .winutil import run_process

# Do not unmarshal a project-controlled .prof in the desktop process.
_RUN = """
import cProfile, json, pathlib, runpy, sys
dest, script, *rest = sys.argv[1:]
sys.argv = [script, *rest]
root = pathlib.Path.cwd()
sys.path.insert(0, str(pathlib.Path(script).resolve().parent))
prof = cProfile.Profile()
try:
    prof.runcall(runpy.run_path, script, run_name="__main__")
finally:
    rows = []
    for row in prof.getstats():
        code = row.code
        if isinstance(code, str) or code.co_filename.startswith("<"):
            continue
        path = pathlib.Path(code.co_filename).resolve()
        if path.is_relative_to(root):
            rows.append([path.relative_to(root).as_posix(), code.co_name, code.co_firstlineno, row.totaltime])
    pathlib.Path(dest).write_text(json.dumps(sorted(rows, key=lambda x: -x[3])[:10]), encoding="utf8")
"""


def profile_command(root, command, source, timeout):
    argv = command if isinstance(command, list) else shlex.split(command, posix=os.name != "nt")
    if not argv or not all(isinstance(x, str) and x for x in argv):
        raise ValueError("测速命令不能为空")
    argv = [x.strip('"') for x in argv]
    script = argv[1].replace("\\", "/") if len(argv) > 1 else ""
    python = (argv[0] in (sys.executable, "python", "python3", "python.exe") and re.fullmatch(r"python(?:3(?:\.\d+)?)?(?:\.exe)?", Path(argv[0]).name, re.I)
              and script.endswith(".py") and script in source and not any(
                  re.search(r"[|&;<>$\x60]", arg) for arg in argv))
    with tempfile.TemporaryDirectory(prefix="optiscout-profile-") as temp:
        path = Path(temp) / "timing.json"
        if python:
            cmd = [sys.executable, "-I", "-B", "-c", _RUN, str(path), *argv[1:]]
        elif isinstance(command, list):
            cmd = command
        else:
            cmd = ([os.environ.get("COMSPEC", "cmd.exe"), "/d", "/s", "/c", command] if os.name == "nt"
                   else ["/bin/sh", "-c", command])
        proc = run_process(cmd, cwd=root, timeout=timeout)
        data = dict(kind="bench", command=redact(command), seconds=round(proc.elapsed, 6),
                    exit_code=proc.returncode, timed_out=proc.timed_out, ok=not proc.timed_out and proc.returncode == 0,
                    output=redact(proc.stdout + "\n" + proc.stderr).strip()[-600:], hotspots=[])
        if python and data["ok"] and path.is_file() and not path.is_symlink() and path.stat().st_size < 16384:
            for name, function, line, total in json.loads(path.read_text("utf8"))[:10]:
                if (name in source and isinstance(function, str) and type(line) is int and line > 0 and
                        type(total) in (float, int) and 0 <= total <= proc.elapsed * 2):
                    data["hotspots"].append(dict(file=name, function=redact(function)[:100], line=line,
                        cumulative_seconds=round(total, 6), wall_pct=round(100 * total / max(proc.elapsed, 1e-9), 2),
                        source="\n".join(redact(source[name]).splitlines()[line-1:line+12])[:600]))
        return data
