"""项目扫描应复用一次 Git 探测，并保持项目身份、忽略规则和工作区状态。"""
import hashlib
import shutil
import subprocess
from unittest.mock import patch

from optiscout import scan
from test_core import LocalCase


class ScanProfileTests(LocalCase):
    def git(self, *args):
        if not shutil.which("git"):
            self.skipTest("未安装 Git")
        result = subprocess.run(
            ["git", "-c", "user.name=Offline Test", "-c", "user.email=offline@example.invalid",
             "-c", "commit.gpgSign=false", *args],
            cwd=self.work, capture_output=True, timeout=20, check=True,
        )
        return result.stdout.decode("utf-8").strip()

    def test_plain_folder_needs_only_one_git_probe_and_keeps_local_ignores(self):
        self.put(".gitignore", "*.tmp\n")
        self.put("ignored.tmp", "ignore")
        self.put("source.py", "print(1)")
        with patch.object(scan, "git", return_value="") as calls:
            result, source = scan.profile(self.work, self.cfg)
        self.assertEqual(set(source), {".gitignore", "source.py"})
        self.assertEqual(result["git"], dict(head=None, dirty=None, remotes=[]))
        self.assertEqual(calls.call_count, 1)

    def test_git_root_reads_head_and_changes_together(self):
        self.git("init", "-q")
        self.git("remote", "add", "origin", "https://example.org/studio/test.git")
        self.put("main.py", "print(1)\n")
        with patch.object(scan, "git", wraps=scan.git) as calls:
            result, source = scan.profile(self.work, self.cfg)
        self.assertIsNone(result["git"]["head"])
        self.assertTrue(result["git"]["dirty"])
        self.assertEqual(list(source), ["main.py"])
        self.assertEqual(result["git"]["remotes"], ["example.org/studio/test"])
        self.assertLessEqual(calls.call_count, 4)
        self.git("add", "main.py")
        self.git("commit", "-q", "-m", "fixture")
        head = self.git("rev-parse", "HEAD")
        for detached in (False, True):
            if detached:
                self.git("checkout", "-q", "--detach", head)
            with self.subTest(detached=detached):
                result, _ = scan.profile(self.work, self.cfg)
                self.assertEqual(result["git"]["head"], head)
                self.assertFalse(result["git"]["dirty"])
        self.put("main.py", "print(2)\n")
        self.assertTrue(scan.profile(self.work, self.cfg)[0]["git"]["dirty"])

    def test_sibling_projects_and_ignored_nested_folders_remain_separate(self):
        self.git("init", "-q")
        self.git("remote", "add", "origin", "https://example.org/test/demo.git")
        self.put(".gitignore", "忽略项目/\n*.tmp\n")
        for name in ("子项目 A", "子项目 B", "忽略项目"):
            self.put(name + "/main.py", "pass\n")
            self.put(name + "/ignored.tmp", "tmp")
            self.put(name + "/.gitignore", "note.txt\n")
            self.put(name + "/note.txt", "ignored")
            root = self.work / name
            result, sources = scan.profile(root, self.cfg)
            expected_key = hashlib.sha256(("example.org/test/demo/" + name).encode()).hexdigest()[:16]
            self.assertEqual(result["project_key"], expected_key)
            self.assertEqual(result["project_key"], scan.project_key(root, result["git"]["remotes"]))
            self.assertEqual("ignored.tmp" in sources, name == "忽略项目")
            self.assertIn("main.py", sources)
            self.assertNotIn("note.txt", sources)
