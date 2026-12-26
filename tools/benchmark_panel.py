"""用临时离线记录测量列表和详情的正常轮询，不接触用户配置。"""
import argparse
import http.client
import json
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from optiscout.common import save
from optiscout.webui import PanelServer


def benchmark(folder, records, rounds):
    for n in range(records):
        path = folder / f"sample-{n:04d}"
        save(path / "state.json", kind="run", status="done", project_key=f"project-{n % 10}",
             project_name=f"示例项目 {n % 10}", created="2026-01-01T12:00:00",
             stages={"report": {"status": "done"}})
        save(path / "report.json", counts={"total": 4, "verified": 3}, simulated=True)
    with PanelServer(("127.0.0.1", 0), {"record_root": str(folder)}) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()

        def get(route, **params):
            conn = http.client.HTTPConnection(*server.server_address, timeout=30)
            try:
                start = time.perf_counter()
                conn.request("GET", route + ("?" + urlencode(params) if params else ""))
                response = conn.getresponse()
                data = response.read()
                assert response.status == 200, response.status
                return json.loads(data), (time.perf_counter() - start) * 1000, len(data)
            finally:
                conn.close()

        try:
            initial, cold, size = get("/api/runs")
            assert len(initial["runs"]) == records
            rid = initial["runs"][0]["id"]
            view, _, _ = get("/api/run", id=rid)
            lists, details = [], []
            for _ in range(rounds):
                reply, ms, hot_size = get("/api/runs", stamp=initial.get("stamp", ""))
                assert reply.get("unchanged") or reply.get("runs") == initial["runs"]
                lists.append(ms)
                reply, ms, _ = get("/api/run", id=rid, stamp=view["stamp"])
                assert reply.get("unchanged")
                details.append(ms)
            print(f"{records} 条记录，预热后各取 {rounds} 次的中位数")
            print(f"首次列表 {cold:.2f} ms / {size} 字节")
            print(f"列表轮询 {statistics.median(lists):.2f} ms / {hot_size} 字节")
            print(f"详情轮询 {statistics.median(details):.2f} ms")
        finally:
            server.shutdown()
            worker.join()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--records", type=int, default=500)
    parser.add_argument("--rounds", type=int, default=9)
    args = parser.parse_args()
    if min(args.records, args.rounds) < 1:
        parser.error("记录和重复次数必须为正数")
    with tempfile.TemporaryDirectory() as root:
        benchmark(Path(root).resolve(), args.records, args.rounds)
