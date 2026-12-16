import json
import urllib.error
from unittest.mock import patch

from optiscout.backends import magpie
from optiscout.privacy import Sanitizer
from optiscout.search import Search
from optiscout.winutil import ProcResult
from test_core import LocalCase


class SearchTests(LocalCase):
    def setUp(self):
        super().setUp()
        cfg = self.cfg["search"]
        cfg.pop("fixtures")
        self.search = Search(cfg, self.work, Sanitizer("private-project", self.cfg), None)
        self.repo = dict(visibility="public", private=False, default_branch="main", stargazers_count=3,
                         license={"spdx_id": "MIT"}, pushed_at="2025-01-01", topics=["cache"])

    def test_github_gh(self):
        results = [[{"fullName": "team/demo"}], self.repo, {"object": {"sha": "f"*40}}]
        with patch("optiscout.search.shutil.which", return_value="gh"), \
                patch("optiscout.search.run_process", side_effect=[
                    ProcResult(0, json.dumps(obj), "", False, 0) for obj in results]) as cli, \
                patch.object(self.search, "pace") as pace:
            hit = self.search.query("github", "python cache", "C")[0]
        self.assertEqual(hit["pinned_sha"], "f"*40)
        self.assertEqual(hit["license"], "MIT")
        self.assertEqual(3, pace.call_count)
        self.assertIn("--visibility", cli.call_args_list[0].args[0])
        self.assertEqual(cli.call_args_list[-1].args[0][-1], "repos/team/demo/git/ref/heads/main")

    def test_github_rest(self):
        with patch("optiscout.search.shutil.which", return_value=None), \
                patch.object(self.search, "pace"), patch("optiscout.search.get_json", side_effect=[
                    {"items": [{"full_name": "team/demo"}]}, self.repo, {"object": {"sha": "b"*40}}
                ]) as fetch:
            hit = self.search.query("github", "python", "C")[0]
        self.assertEqual(hit["stars"], 3)
        for call in fetch.call_args_list:
            self.assertTrue(call.args[0].startswith("https://api.github.com/"))

    def test_npm_and_pypi(self):
        obj = dict(name="tenacity", license_expression="Apache-2.0", version="1.0")
        with patch("optiscout.search.get_json", side_effect=[
            {"info": obj, "urls": [{"upload_time_iso_8601": "2021-03-04"}]},
            {"objects": [{"package": {"name": "retry", "links": {"npm": "https://www.npmjs.com/package/retry"}}}]}
        ]) as fetch:
            self.assertEqual(self.search.query("pypi", "python retry", "C"), [])
            self.assertEqual(self.search.query("pypi", "tenacity", "C")[0]["license"], "Apache-2.0")
            self.assertEqual(self.search.query("npm", "retry", "C")[0]["name"], "retry")
            self.assertEqual(fetch.call_count, 2)

    def test_rate_limit_stops_provider(self):
        with patch("optiscout.search.get_json", side_effect=urllib.error.HTTPError(
                "https://example.org", 429, "limited", {}, None)) as fetch:
            for term in ("cachetools", "tenacity"):
                self.assertEqual(self.search.query("pypi", term, "C"), [])
            fetch.assert_called_once()
        self.assertEqual(self.search.queries[0]["status"], "HTTP 429")

    def test_offline_cache_only(self):
        obj = {"objects": [{"package": {"name": "cache", "links": {"npm": "https://www.npmjs.com/package/cache"}}}]}
        with patch("optiscout.search.get_json", return_value=obj) as fetch:
            self.search.query("npm", "cache", "C")
            self.search.offline = True
            self.assertTrue(self.search.query("npm", "cache", "D"))
            self.assertFalse(self.search.query("npm", "retry", "D"))
            self.assertFalse(self.search.query("web", "retry", "D"))
            fetch.assert_called_once()

    def test_magpie_refresh(self):
        cfg = dict(model="pick:deepseek", base_url="http://127.0.0.1:12345")
        with patch("optiscout.backends.urllib.request.build_opener") as opener, \
                patch("optiscout.backends.json.load", side_effect=[
                    {"data": [{"id": "google/deepseek"}, {"id": "local/deepseek-1"}]},
                    {"content": [{"type": "text", "text": "one"}]},
                    {"data": [{"id": "local/deepseek-2"}]},
                    {"content": [{"type": "text", "text": "two"}]}]):
            self.assertEqual(magpie(cfg, "test", 1)[0], "one")
            self.assertEqual(magpie(cfg, "test", 1)[0], "two")
            calls = opener.return_value.open.call_args_list
            self.assertEqual(json.loads(calls[1].args[0].data)["model"], "local/deepseek-1")
            self.assertEqual(json.loads(calls[3].args[0].data)["model"], "local/deepseek-2")
        with self.assertRaises(ValueError):
            magpie(dict(cfg, base_url="https://example.org:443"), "test", 1)
