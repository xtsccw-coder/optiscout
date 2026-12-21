"""Desktop operations must stay separate from the read-only HTTP panel."""
import json
import subprocess
from pathlib import Path
from unittest.mock import patch

from optiscout.common import ROOT, local_config_path
from optiscout.desktop import request, run
from test_core import LocalCase


class DesktopTests(LocalCase):
    def test_installed_config_survives_replacement(self):
        app = self.work / "app"
        app.mkdir()
        self.assertEqual(local_config_path(app), app / "config.local.json")
        (app / "desktop.json").write_text("{}", encoding="utf8")
        with patch.object(Path, "home", return_value=self.work):
            self.assertEqual(local_config_path(app), self.work / ".optiscout/config.local.json")

    def test_rejects_arbitrary_commands_and_paths(self):
        for value in ("", "adopt", "sample\textra", "run\t--force", "preview\t.", "analyze\t"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                request(value)

    def test_offline_modes_and_explicit_analysis(self):
        mode, target, flags = request("sample")
        self.assertEqual((mode, target), ("sample", ROOT / "tests/fixtures/sample_project"))
        self.assertEqual(flags[:2], ["--offline", "--config"])
        for mode, expected in (("preview", ["--dry-run"]), ("analyze", [])):
            self.assertEqual(request(mode + "\t" + str(self.work.resolve())),
                             (mode, self.work.resolve(), expected))

    def test_untrusted_folder_name_is_one_argument(self):
        folder = self.work / "示例 & (test) !"
        folder.mkdir()
        result = subprocess.CompletedProcess([], 0, json.dumps({"ok": True}).encode())
        with patch("optiscout.desktop.subprocess.run", return_value=result) as spawn, \
                patch("optiscout.desktop.send") as send:
            run("preview\t" + str(folder.resolve()), {"record_root": str(self.work / "history")})
        argv = spawn.call_args.args[0]
        self.assertEqual(argv[argv.index("run") + 1], str(folder.resolve()))
        self.assertIn("--dry-run", argv)
        self.assertNotIn("shell", spawn.call_args.kwargs)
        self.assertEqual([c.kwargs["event"] for c in send.call_args_list], ["started", "done"])
        self.assertEqual(send.call_args_list[0].kwargs["id"], send.call_args_list[1].kwargs["id"])
