"""在临时目录里比较普通文件夹与 Git 项目的扫描耗时及结果，不运行样例代码。"""
import argparse
import hashlib
import json
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from optiscout import scan
from optiscout.common import ROOT, config


def measure(folder, cfg, rounds):
    elapsed = []
    signatures = set()
    for n in range(rounds + 1):
        with patch.object(scan, "git", wraps=scan.git) as calls:
            start = time.perf_counter()
            result, source = scan.profile(folder, cfg, compact=True)
            ms = (time.perf_counter() - start) * 1000
        if n:
            elapsed.append(ms)
        index = []
        selected = scan.excerpts(source, 54000, entries=result["entries"], index=index)
        checked = [result["file_hashes"], result["entries"], result["outline"], selected, index]
        signatures.add(hashlib.sha256(json.dumps(checked, ensure_ascii=False).encode("utf8")).hexdigest()[:16])
    assert len(signatures) == 1
    print(f"{len(source)} 个文件，Git 探测及查询 {calls.call_count} 次，"
          f"{rounds} 次中位数 {statistics.median(elapsed):.2f} ms，结果摘要 {signatures.pop()}")


def benchmark(folder, rounds, modules):
    cfg = config(ROOT / "tests/fixtures/fake.json")
    (folder / "main.py").write_text("print('hello')\n", encoding="utf8")
    (folder / "requirements.txt").write_text("tenacity~=9.0\n", encoding="utf8")
    measure(folder, cfg, rounds)
    subprocess.run(["git", "init", "-q"], check=True, cwd=folder, timeout=15)
    (folder / ".gitignore").write_text("*.tmp\n", encoding="utf8")
    for n in range(modules):
        directory = folder / f"module-{n:03d}"
        directory.mkdir()
        for k in range(40):
            body = f"def parse_{n}_{k}(rows):\n    return [row.strip().casefold() for row in rows if row]\n\n"
            (directory / f"part-{k:03d}.py").write_text(body * 8, encoding="utf8")
        for k in range(4):
            (directory / f"ignored-{k}.tmp").write_text("ignore", encoding="utf8")
    measure(folder, cfg, rounds)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--modules", type=int, default=60)
    parser.add_argument("--rounds", type=int, default=5)
    args = parser.parse_args()
    if min(args.modules, args.rounds) < 1:
        parser.error("模块数和重复次数必须为正数")
    with tempfile.TemporaryDirectory() as root:
        benchmark(Path(root).resolve(), args.rounds, args.modules)
