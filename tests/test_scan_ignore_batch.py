import hashlib
import io
import stat
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from optiscout import scan


class ScanIgnoreTests(unittest.TestCase):
    def setUp(self):
        self.root = Path("virtual")
        self.tree = {}
        self.data = {}
        self.links = set()
        self.junctions = set()
        self.ignored = set()
        self.repo = True
        self.root_ignored = False
        self.visited = []
        self.check_ignore_calls = 0
        self.batches = []
        self.hashes = {}

        def rel(path):
            return path.relative_to(self.root).as_posix()

        def read(path):
            value = self.data.get(rel(path), b"ok")
            if isinstance(value, Exception):
                raise value
            return value

        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("unexpected process")))
        self.enterContext(patch.object(scan, "git", self.git))
        self.enterContext(patch.object(scan.os, "walk", self.walk))
        self.enterContext(patch.object(Path, "is_symlink", lambda p: rel(p) in self.links))
        self.enterContext(patch.object(Path, "is_junction", lambda p: rel(p) in self.junctions,
                                       create=True))
        self.enterContext(patch.object(Path, "resolve", lambda p: p))
        self.enterContext(patch.object(Path, "exists", lambda p: rel(p) in self.data))
        self.enterContext(patch.object(Path, "is_file", lambda p: p.name != ".gitignore"
                                       or rel(p) in self.data))
        self.enterContext(patch.object(Path, "stat", lambda p: SimpleNamespace(st_size=len(read(p)))))
        self.enterContext(patch.object(Path, "lstat", lambda p: SimpleNamespace(
            st_mode=stat.S_IFLNK if rel(p) in self.links else stat.S_IFREG, st_size=len(read(p)))))
        self.enterContext(patch.object(Path, "open", lambda p, mode: io.BytesIO(read(p))))
        self.enterContext(patch.object(Path, "read_text", lambda p, *a, **kw: read(p).decode("utf8")))

    def walk(self, base):
        parent = Path(base).relative_to(self.root).as_posix()
        self.visited.append(parent)
        dirs, names = self.tree[parent]
        # 与 os.walk 一样，让调用方可以在继续遍历前原地删掉目录。
        dirs = list(dirs)
        yield str(base), dirs, list(names)
        for name in dirs:
            yield from self.walk(Path(base) / name)

    def git(self, root, *args, stdin=None):
        self.assertEqual(root, self.root)
        if args == ("rev-parse", "--is-inside-work-tree"):
            self.assertIsNone(stdin)
            return "true" if self.repo else "false"
        self.check_ignore_calls += 1
        if args == ("check-ignore", "--no-index", "."):
            self.assertTrue(self.repo)
            self.assertIsNone(stdin)
            return "." if self.root_ignored else ""
        self.assertTrue(self.repo and not self.root_ignored)
        self.assertEqual(args, ("check-ignore", "--no-index", "-z", "--stdin"))
        self.assertTrue(stdin.endswith("\0"))
        paths = stdin[:-1].split("\0")
        self.assertNotIn("", paths)
        self.batches.append(paths)
        return "".join(path + "\0" for path in paths if path in self.ignored)

    def collect(self, limit=1024):
        return list(scan.files(self.root, limit, self.root / "excluded", self.hashes))

    def assert_checked(self, expected):
        self.assertCountEqual([p for batch in self.batches for p in batch], expected)

    def test_contract_nested_paths_and_order(self):
        self.tree = {
            ".": (["z", "skip", "a", "empty"], ["同 名.py", "main.py"]),
            "a": (["inner", "skip"], ["main.py", "a b.py"]),
            "a/inner": ([], ["main.py"]),
            "empty": ([], []),
            "z": ([], ["main.py"]),
        }
        self.ignored = {"skip", "a/skip", "a/main.py"}
        self.data["同 名.py"] = "你好".encode("utf-8-sig")
        self.assertEqual(self.collect(), [
            ("main.py", "ok"), ("同 名.py", "你好"), ("a/a b.py", "ok"),
            ("a/inner/main.py", "ok"), ("z/main.py", "ok"),
        ])
        self.assertEqual(self.hashes["同 名.py"], hashlib.sha256(self.data["同 名.py"]).hexdigest())
        self.assertCountEqual(self.visited, [".", "a", "a/inner", "empty", "z"])
        self.assert_checked(["a", "empty", "skip", "z", "同 名.py", "main.py", "a/inner",
                             "a/skip", "a/main.py", "a/a b.py", "a/inner/main.py", "z/main.py"])

    def test_contract_all_ignored(self):
        self.tree = {".": (["skip"], ["main.py"])}
        self.ignored = {"skip", "main.py"}
        self.assertEqual(self.collect(), [])
        self.assertEqual(self.visited, ["."])
        self.assert_checked(["skip", "main.py"])

    def test_contract_empty_root(self):
        self.tree = {".": ([], [])}
        self.assertEqual(self.collect(), [])
        self.assertEqual(self.batches, [])

    def test_contract_no_ignores_and_file_filters(self):
        names = ["ok.py", "linked.py", ".env.local", "private.key", "large.py",
                 "binary", "invalid", "unreadable"]
        self.tree = {".": (["build", "link", "junction", "excluded", "custom_env"], names)}
        self.links = {"link", "linked.py"}
        self.junctions = {"junction"}
        self.data = {"custom_env/pyvenv.cfg": b"", "large.py": b"12345", "binary": b"\0",
                     "invalid": b"\xff", "unreadable": PermissionError()}
        self.assertEqual(self.collect(limit=4), [("ok.py", "ok")])
        self.assertEqual(list(self.hashes), ["ok.py"])
        self.assert_checked(names)

    def test_contract_git_error_propagates(self):
        self.tree = {".": ([], ["file.py"])}
        with patch.object(scan, "git", side_effect=["true", "", OSError("git failed")]):
            with self.assertRaisesRegex(OSError, "git failed"):
                self.collect()

    def test_file_growth_between_stat_and_read_is_bounded(self):
        self.tree = {".": ([], ["main.py", "requirements.txt"])}
        self.data = {"main.py": b"abc", "requirements.txt": b"x"}
        handles = []

        def open_growing(path, mode):
            stream = io.BytesIO(b"pass" if path.name == "main.py" else b"z" * 10000)
            handles.append(stream)
            stream.close = lambda: None
            return stream

        skipped = []
        with patch.object(Path, "open", open_growing):
            data = list(scan.files(self.root, 4, None, skipped_manifests=skipped))
        self.assertEqual(data, [("main.py", "pass")])
        self.assertEqual(skipped, ["requirements.txt"])
        self.assertEqual(handles[-1].tell(), 5)

    def test_contract_local_ignore_rules(self):
        self.tree = {".": (["skip", "src"], [".gitignore", "drop.py"]),
                     "src": ([], [".gitignore", "keep.py", "drop.py"])}
        self.data = {".gitignore": b"skip/\n*.py", "src/.gitignore": b"!keep.py"}
        for self.repo, self.root_ignored in [(False, False), (True, True)]:
            with self.subTest(repo=self.repo):
                self.assertEqual(self.collect(), [(".gitignore", "skip/\n*.py"),
                                                  ("src/.gitignore", "!keep.py"),
                                                  ("src/keep.py", "ok")])
                self.assertEqual(self.batches, [])

    def test_local_directory_and_root_patterns(self):
        self.repo = False
        self.tree = {".": (["src", "cache"], ["same", "top.py", "debug.py"]),
                     "src": (["sub"], ["top.py", "a.log", "debug.py"]),
                     "src/sub": ([], ["ok.log", "debug.py"])}
        self.data[".gitignore"] = b"same/\ncache/\n/top.py\nsrc/*.log\n**/debug.py\n"
        self.assertEqual(self.collect(), [("same", "ok"), ("src/top.py", "ok"), ("src/sub/ok.log", "ok")])
        self.assertNotIn("cache", self.visited)

    def test_local_nested_negation_and_literal_names(self):
        self.repo = False
        self.tree = {".": (["a", "b"], ["#notes", "!important", "file1.py", "filex.py"]),
                     "a": (["sub"], ["keep.py", "drop.py"]), "a/sub": ([], ["keep.py"]),
                     "b": ([], ["keep.py"])}
        self.data = {".gitignore": b"\\#notes\n\\!important\nfile[0-9].py\n**/keep.py\n",
                     "a/.gitignore": b"!/keep.py\ndrop.py"}
        self.assertEqual(self.collect(), [("filex.py", "ok"), ("a/keep.py", "ok")])

    def test_local_globstar_and_exceptions_in_children(self):
        self.repo = False
        self.tree = {".": (["a", "b"], []), "a": (["sub"], ["drop", "keep"]),
                     "a/sub": ([], ["drop", "keep"]), "b": (["q"], ["log1", "log11"]),
                     "b/q": ([], ["log2", "test"])}
        self.data[".gitignore"] = b"a/**\n!a/keep\n!a/sub/\n!a/sub/keep\nb/**/log?\n"
        self.assertEqual(self.collect(), [(k, "ok") for k in ("a/keep", "a/sub/keep", "b/log11", "b/q/test")])

    def test_local_escaped_spaces_and_glob_characters(self):
        self.repo = False
        self.tree = {".": ([], ["name ", "name", "a[b]", "ab", "ok"])}
        self.data[".gitignore"] = b"name\\   \na\\[b]   \n"
        self.assertEqual(self.collect(), [(k, "ok") for k in ("ab", "name", "ok")])

    def test_wide_tree(self):
        dirs = [f"d{i:04d}" for i in range(1000)]
        self.tree = {".": (dirs, [])}
        self.tree.update({d: ([], ["keep.py", "drop.py"]) for d in dirs[:-1]})
        keep = [f"d{i:04d}/keep.py" for i in range(999)]
        drop = [f"d{i:04d}/drop.py" for i in range(999)]
        self.ignored = {"d0999", *drop}

        self.assertEqual(self.collect(), [(path, "ok") for path in keep])
        self.assertCountEqual(self.visited, [".", *dirs[:-1]])
        self.assert_checked(dirs + keep + drop)
        self.assertEqual(self.check_ignore_calls, 1 + len(self.batches))
        self.assertGreater(self.check_ignore_calls, 0)
        self.assertLessEqual(self.check_ignore_calls, 4)
        for batch in self.batches:
            self.assertLessEqual(len(batch), 1024)
            self.assertLessEqual(sum(len(p.encode("utf8")) + 1 for p in batch), 256 * 1024)

    def test_link_replaced_while_waiting_for_output(self):
        self.tree = {".": (["a", "b"], []), "a": ([], ["first.py"]),
                     "b": (["child"], ["later.py"])}
        files = scan.files(self.root, 1024, None)
        self.assertEqual(next(files), ("a/first.py", "ok"))
        self.links.add("b")
        self.assertEqual(list(files), [])
        self.assertNotIn("b/child", self.visited)

    def test_path_count_boundary(self):
        for count, sizes in [(1023, [1023]), (1024, [1024]), (1025, [1024, 1])]:
            with self.subTest(count=count):
                self.batches.clear()
                names = [f"f{i:04d}.py" for i in range(count)]
                self.tree = {".": ([], names)}
                self.ignored = {"f0000.py", "f1024.py"}
                self.assertEqual(self.collect(), [(p, "ok") for p in names[1:1024]])
                self.assert_checked(names)
                self.assertEqual([len(batch) for batch in self.batches], sizes)

    def test_utf8_byte_boundary_and_oversized_path(self):
        # 前两条加上各自的 NUL 正好占 256 KiB，第三条触发分批。
        first = "a" + "界" * 43690
        second = "b" + "界" * 43690
        oversized = "d" * (256 * 1024)
        names = [first, second, "c", oversized, "e"]
        self.tree = {".": ([], names)}
        self.ignored = {second, "c", oversized}
        self.assertEqual(self.collect(), [(first, "ok"), ("e", "ok")])
        self.assertEqual(self.batches, [[first, second], ["c"], [oversized], ["e"]])

    def test_multiple_levels_and_pruning_across_batches(self):
        dirs = [f"d{i:04d}" for i in range(1025)]
        self.tree = {".": (dirs, [])}
        self.tree.update({d: ([], []) for d in dirs[1:-1]})
        self.tree["d0001"] = (["skip", "sub"], ["b.py"])
        self.tree["d0001/sub"] = ([], ["a.py"])
        self.tree["d1023"] = ([], ["c.py"])
        self.ignored = {"d0000", "d1024", "d0001/skip"}

        self.assertEqual(self.collect(), [("d0001/b.py", "ok"), ("d0001/sub/a.py", "ok"),
                                          ("d1023/c.py", "ok")])
        self.assertCountEqual(self.visited, [".", *dirs[1:-1], "d0001/sub"])
        self.assertEqual(self.batches[:2], [dirs[:1024], dirs[1024:]])
        self.assertEqual(len(self.batches), 4)
        self.assertCountEqual(self.batches[2], ["d0001/skip", "d0001/sub", "d0001/b.py", "d1023/c.py"])
        self.assertEqual(self.batches[3], ["d0001/sub/a.py"])
