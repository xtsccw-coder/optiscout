"""Run every selected unittest in disposable copies, including subprocess fixtures."""
import argparse
import concurrent.futures
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
SLOW = ("test_differential", "test_improve", "test_pivot", "test_patrol", "test_optimization",
        "test_live2_fix", "test_ui_and_cli", "test_plan", "test_frontend1", "test_desktop_v2")


def ids(suite):
    for case in suite:
        if isinstance(case, unittest.TestSuite):
            yield from ids(case)
        else:
            yield case.id()


def copy_source(target):
    for name in ("optiscout", "tests", "prompts", "docs", "tools", "desktop", "assets", ".github"):
        shutil.copytree(ROOT/name, target/name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for name in ("README.md", "LICENSE", "NOTICE", "SECURITY.md", "CONTRIBUTING.md", "CHANGELOG.md",
                 "config.default.json", "optiscout.py", "optiscout.cmd", "optiscout-drop.cmd",
                 "optiscout_ui.pyw", ".gitattributes", ".gitignore", "pyproject.toml"):
        if (ROOT/name).is_file():
            shutil.copyfile(ROOT/name, target/name)


def worker(job):
    i, cases = job
    with tempfile.TemporaryDirectory(prefix="optiscout-suite-") as tmp:
        dest = Path(tmp).resolve()
        copy_source(dest)
        env = dict(os.environ, PYTHONUTF8="1", PYTHONPATH=str(dest/"tests"))
        env.pop("PYTHONHOME", None)
        if os.name == "nt" and shutil.which("git"):
            git_root = Path(shutil.which("git")).resolve().parents[1]
            for arch in ("ucrt64", "mingw64"):
                native = git_root / arch / "bin"
                if (native / "git.exe").is_file():
                    env["PATH"] = str(native) + os.pathsep + env["PATH"]
                    break
        run = subprocess.run([sys.executable, "-B", "-m", "unittest", "-v", *cases],
                             cwd=dest, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        out = run.stdout.decode("utf8", "replace").replace("\r\n", "\n")
        passed = not run.returncode and f"Ran {len(cases)} test" in out
        if not passed:
            print(out, flush=True)
        print(f"Group {i} · {len(cases)} tests · {'ok' if passed else 'failed'}", flush=True)
        return passed


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--suite", choices=("all", "fast", "slow"), default="all")
    parser.add_argument("--jobs", type=int, default=min(8, os.cpu_count() or 1))
    parser.add_argument("--match", nargs="*", default=[])
    args = parser.parse_args()
    start = time.monotonic()
    sys.path.insert(0, str(ROOT))
    cases = sorted(ids(unittest.defaultTestLoader.discover(str(ROOT/"tests"))))
    if len(set(cases)) != len(cases) or any("_FailedTest" in c for c in cases):
        raise RuntimeError("Test discovery failed")
    cases = [c for c in cases if (args.suite == "all" or c.startswith(SLOW) == (args.suite == "slow"))
             and (not args.match or any(word in c for word in args.match))]
    if not cases or args.jobs <= 0:
        parser.error("Select at least one test and one worker")
    count = min(args.jobs, len(cases))
    print(f"{len(cases)} tests, {count} workers", flush=True)
    with concurrent.futures.ThreadPoolExecutor(count) as pool:
        results = list(pool.map(worker, [(n+1, cases[n::count]) for n in range(count)]))
    print(f"{len(cases)} tests · {time.monotonic()-start:.2f}s · {'PASS' if all(results) else 'FAIL'}")
    return int(not all(results))


if __name__ == "__main__":
    raise SystemExit(main())
