"""运行面板的历史列表和指定记录轮询；只在临时目录使用本机 HTTP。"""
import http.client
import json
import os
import shutil
import threading
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

from optiscout import webui
from optiscout.common import save
from test_core import LocalCase


class PanelHistoryTests(LocalCase):
    def setUp(self):
        super().setUp()
        self.root = self.work / "runs"
        self.folder = self.root / "示例 & 1"
        self.state = dict(project_name="项目甲", status="done", stages={"report": {"status": "done"}})
        save(self.folder / "state.json", **self.state)
        save(self.folder / "report.json", counts={"total": 3})
        self.server = webui.PanelServer(("127.0.0.1", 0), self.cfg)
        self.addCleanup(self.server.server_close)
        thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 3)
        self.addCleanup(self.server.shutdown)

    def get(self, route="/api/runs", expected=200, **params):
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        try:
            conn.request("GET", route + "?" + urlencode(params))
            response = conn.getresponse()
            data = json.loads(response.read())
            self.assertEqual(response.status, expected, data)
            return data
        finally:
            conn.close()

    def test_list_stamp_tracks_summary_but_not_log_traffic(self):
        first = self.get()
        self.assertEqual(first["runs"][0]["total_count"], 3)
        with patch.object(webui, "run_stamp", side_effect=AssertionError("列表不应读取全部详情")):
            (self.folder / "log.txt").write_text("追加日志", encoding="utf8")
            self.assertEqual(self.get(stamp=first["stamp"]), {"unchanged": True})
        save(self.folder / "plans" / "p.json", id="p")
        more = self.get(stamp=first["stamp"])
        self.assertEqual(more["runs"][0]["plans_count"], 1)
        self.assertNotEqual(more["stamp"], first["stamp"])
        (self.folder / "plans" / "p.json").unlink()
        save(self.folder / "report.json", counts={"total": 9})
        latest = self.get(stamp=more["stamp"])["runs"][0]
        self.assertEqual((latest["plans_count"], latest["total_count"]), (0, 9))

    def test_same_size_replacement_invalidates_list_and_detail(self):
        first = self.get()
        detail = self.get("/api/run", id=self.folder.name)
        file = self.folder / "state.json"
        before = file.stat()
        save(file, **dict(self.state, project_name="项目乙"))
        os.utime(file, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.assertEqual(file.stat().st_size, before.st_size)
        self.assertEqual(self.get()["runs"][0]["project_name"], "项目乙")
        changed = self.get("/api/run", id=self.folder.name, stamp=detail["stamp"])
        self.assertEqual(changed["project_name"], "项目乙")
        self.assertNotEqual(self.get()["stamp"], first["stamp"])

    def test_single_run_does_not_probe_unrelated_records(self):
        sibling = self.root / "another"
        save(sibling / "state.json", **self.state)
        original = Path.is_file

        def check(path):
            self.assertNotEqual(path.parent, sibling)
            return original(path)

        with patch.object(Path, "is_file", check):
            view = self.get("/api/run", id=self.folder.name)
            self.assertEqual(view["id"], self.folder.name)
            self.assertEqual(self.get("/api/run", id=self.folder.name, stamp=view["stamp"]), {"unchanged": True})
        for invalid in ("../another", "ANOTHER", "_projects", ""):
            self.get("/api/run", expected=404, id=invalid)

    def test_deleted_and_corrupt_runs_do_not_linger_in_cache(self):
        save(self.root / "probe" / "state.json", kind="probe")
        first = self.get()
        (self.folder / "state.json").write_text("{", encoding="utf8")
        broken = self.get(stamp=first["stamp"])
        self.assertEqual((broken["runs"], broken["skipped_corrupt"]), ([], 1))
        save(self.folder / "state.json", **self.state)
        restored = self.get(stamp=broken["stamp"])
        self.assertEqual(len(restored["runs"]), 1)
        shutil.rmtree(self.folder)
        self.assertEqual(self.get(stamp=restored["stamp"])["runs"], [])
        self.assertNotIn(self.folder.name, self.server._cache)

    def test_transient_report_read_is_retried_without_another_write(self):
        real_read = webui.optional

        def unavailable(path):
            return None if path.name == "report.json" else real_read(path)

        with patch.object(webui, "optional", side_effect=unavailable):
            missing = self.get()
            self.assertFalse(missing["runs"][0]["has_report"])
        restored = self.get(stamp=missing["stamp"])
        self.assertEqual(restored["runs"][0]["total_count"], 3)

    def test_detail_tracks_project_patrol_updates_in_the_same_mode(self):
        save(self.folder / "state.json", **self.state, project_key="demo",
             simulated=True, run_options={"offline": True})
        project = self.root / "_projects" / "demo"
        query = {"id": self.folder.name}
        first = self.get("/api/run", **query)
        save(project / "patrol_state.live.online.json", last_tracked="unrelated")
        self.assertEqual(self.get("/api/run", stamp=first["stamp"], **query), {"unchanged": True})
        save(project / "patrol_state.simulated.offline.json", last_tracked="2026-01-05")
        refreshed = self.get("/api/run", stamp=first["stamp"], **query)
        self.assertEqual(refreshed["patrol"]["last_tracked"], "2026-01-05")
