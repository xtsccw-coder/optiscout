"""只读公开检索。每个实际请求单独限速，缓存按来源、查询和检索参数隔离。"""
import json
import os
import re
import shutil
import time
import urllib.error
import urllib.request
from urllib.parse import quote, urlencode

from .backends import NoRedirect
from .common import digest, read, save
from .privacy import safe_data, valid_url
from .winutil import run_process


def response_headers(response):
    keys = {"etag", "x-ratelimit-remaining", "x-ratelimit-reset", "retry-after"}
    return {k.lower(): v for k, v in (response.headers or {}).items() if k.lower() in keys}


def fetch_json(url, timeout, etag=None) -> tuple[dict | None, dict, int]:
    headers = {"User-Agent": "optiscout/0.1", "Accept": "application/json"}
    if etag:
        headers["If-None-Match"] = etag
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=timeout) as response:
            headers = response_headers(response)
            if response.status == 304:
                return None, headers, 304
            raw = response.read(5_000_001)
            if len(raw) > 5_000_000:
                raise ValueError("公开接口响应过大")
            return json.loads(raw), headers, response.status
    except urllib.error.HTTPError as exc:
        if exc.code == 304:
            return None, response_headers(exc), 304
        raise


class ResponseData(dict):
    """保持 get_json 的字典协议，响应头不混入公开数据字段。"""


def get_json(url, timeout) -> dict:
    data, headers, _ = fetch_json(url, timeout)
    result = ResponseData(data or {})
    result.headers = headers
    return result


def pypi_license(info):
    if info.get("license_expression"):
        return info["license_expression"]
    for row in info.get("classifiers") or []:
        if row.startswith("License ::") and row.split("::")[-1].strip() not in ("OSI Approved", "Other/Proprietary License"):
            return row.split("::")[-1].strip()[:120]
    raw = info.get("license") or ""
    for pattern, label in [(r"GNU\s+Affero\s+General Public|\bAGPL", "AGPL"),
                           (r"GNU\s+(?:Lesser|Library)\s+General Public|\bLGPL", "LGPL"),
                           (r"GNU\s+General Public|\bGPL", "GPL"), (r"\bApache", "Apache"),
                           (r"\bMIT\b", "MIT"), (r"\bBSD", "BSD"), (r"Mozilla Public License|\bMPL", "MPL")]:
        if re.search(pattern, raw, re.I):
            return raw.strip() if len(raw) <= 120 else label
    return raw.strip()[:120] or None


class Search:
    def __init__(self, cfg, folder, sanitizer, model, offline=False, dry=False, fake_web=False, on_query=None):
        self.cfg, self.folder, self.sanitizer = cfg, folder, sanitizer
        self.model, self.offline, self.dry = model, offline, dry
        self.fake_web = fake_web
        self.on_query = on_query
        self.last_headers = {}
        self.last, self.blocked, self.queries = {}, set(), []
        self.limit = min(10, max(1, cfg["limit"]))
        self.timeout = cfg["timeout"]
        self.providers = dict(github=self.github, pypi=self.pypi, npm=self.npm, web=self.web)

    def request(self, provider, url):
        self.pace(provider)
        try:
            data = get_json(url, self.timeout)
        except urllib.error.HTTPError as exc:
            self.last_headers[provider] = response_headers(exc)
            if exc.code in (403, 429):
                self.blocked.add(provider)
            raise
        self.last_headers[provider] = getattr(data, "headers", {})
        return data

    def pace(self, provider):
        gap = max(0.1, float(self.cfg["interval"][provider]))
        delay = self.last.get(provider, -gap) + gap - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        self.last[provider] = time.monotonic()

    def query(self, provider, raw, target):
        if provider not in self.providers:
            raise ValueError("搜索后端不存在")
        query, reasons = self.sanitizer.clean(raw)
        if provider == "pypi" and (query != raw.lower().strip() or not re.fullmatch(r"[a-z0-9][a-z0-9._-]*", query)):
            query = ""
            reasons.append("PyPI 仅核实完整的单一包名")
        entry = dict(target=target, provider=provider, raw=raw, query=query, reasons=reasons, status="中断")
        self.queries.append(entry)
        if self.on_query:
            self.on_query(provider, query)
        if not query:
            entry["status"] = "已拦截"
            return []
        simulated = self.fake_web if provider == "web" else "fixtures" in self.cfg
        key = digest([provider, query, self.limit, self.cfg.get("code"), self.cfg.get("fixtures"), simulated])
        cache = self.folder / "search_cache" / f"{key}.json"
        if self.dry:
            entry["status"] = "预演"
            if provider == "web":
                self.model("web", {"query": query})
            return []
        if cache.is_file():
            data = read(cache)
            if data.get("provider") == provider and data.get("query") == query:
                self.last_headers[provider] = data.get("headers", {})
                entry["status"] = "缓存"
                return data["results"]
        if provider in self.blocked or (self.offline and not simulated):
            entry["status"] = "已跳过"
            return []
        try:
            if simulated and provider != "web":
                results = self.cfg["fixtures"].get(provider, {}).get(query, [])
            else:
                results = self.providers[provider](query)
            results = [safe_data(r) for r in results if isinstance(r, dict) and valid_url(r.get("url"))]
            results = results[:self.limit]
            save(cache, provider=provider, query=query, simulated=simulated, results=results,
                 headers=self.last_headers.get(provider, {}))
            entry["status"] = "模拟" if simulated else "已查询"
            return results
        except urllib.error.HTTPError as exc:
            if exc.code in (403, 429):
                self.blocked.add(provider)
            entry["status"] = f"HTTP {exc.code}"
        except (OSError, ValueError, KeyError, AttributeError, IndexError, TypeError) as exc:
            entry["status"] = f"检索失败（{type(exc).__name__}）"
        return []

    def github(self, query):
        gh = shutil.which("gh")
        env = dict(os.environ, GH_HOST="github.com", GH_PROMPT_DISABLED="1",
                   GH_NO_UPDATE_NOTIFIER="1", GH_NO_EXTENSION_UPDATE_NOTIFIER="1")

        def cli(*args):
            self.pace("github")
            r = run_process([gh, *args], env=env, timeout=self.timeout)
            if r.returncode:
                if re.search("rate limit|HTTP (403|429)", r.stderr, re.I):
                    self.blocked.add("github")
                code = re.search(r"HTTP (403|404|429|451)", r.stderr)
                if code:
                    raise urllib.error.HTTPError("https://api.github.com", int(code[1]), "gh 请求失败", {}, None)
                raise OSError("gh 请求失败")
            output = r.stdout.replace("\r\n", "\n")
            if args[0] == "api" and output.startswith("HTTP/"):
                header, _, output = output.partition("\n\n")
                selected = {"etag", "x-ratelimit-remaining", "x-ratelimit-reset", "retry-after"}
                self.last_headers["github"] = {
                    k.lower(): v.strip() for line in header.splitlines() for k, _, v in [line.partition(":")]
                    if k.lower() in selected}
            return json.loads(output)

        def api(path):
            if gh:
                return cli("api", "--include", "--hostname", "github.com", path)
            return self.request("github", "https://api.github.com/" + path)

        if gh:
            try:
                names = [r["fullName"] for r in cli("search", "repos", query, "--visibility", "public",
                         "--limit", str(self.limit), "--json", "fullName")]
            except OSError:
                if "github" in self.blocked:
                    raise
                gh = None
        if not gh:
            params = urlencode(dict(q=query + " is:public", per_page=self.limit))
            names = [r["full_name"] for r in api("search/repositories?" + params)["items"]]
        if gh and self.cfg.get("code"):
            try:
                hits = cli("search", "code", query + " is:public", "--limit", str(self.limit), "--json", "repository")
                names = [r["repository"]["nameWithOwner"] for r in hits] + names
            except (KeyError, OSError, ValueError):
                if "github" in self.blocked:
                    raise
        results = []
        for name in dict.fromkeys(names):
            if "github" in self.blocked or len(results) >= self.limit:
                break
            if not re.fullmatch(r"[\w.-]+/[\w.-]+", name) or ".." in name:
                continue
            path = "repos/" + name
            try:
                info = api(path)
            except urllib.error.HTTPError as exc:
                if exc.code in (404, 451):
                    continue
                raise
            if info.get("private") or info.get("visibility", "public") != "public":
                continue
            branch = info.get("default_branch")
            sha = None
            if branch:
                try:
                    sha = api(path + "/git/ref/heads/" + quote(branch, safe="/"))["object"]["sha"]
                except (KeyError, OSError, ValueError):
                    if "github" in self.blocked:
                        raise
            results.append(dict(repo_id=info.get("id"), name=name, full_name=name, url="https://github.com/" + name, kind="repo",
                                stars=info.get("stargazers_count"), pushed_at=info.get("pushed_at"),
                                last_update=info.get("pushed_at"), archived=info.get("archived"),
                                license=(info.get("license") or {}).get("spdx_id"),
                                topics=info.get("topics", []), description=info.get("description"),
                                default_branch=branch, pinned_sha=sha))
        return results

    def pypi(self, name):
        obj = self.request("pypi", f"https://pypi.org/pypi/{name}/json")
        info = obj["info"]
        return [dict(name=info["name"], package_name=info["name"], kind="library", url="https://pypi.org/project/" + name + "/",
                     description=info.get("summary"), version=info.get("version"),
                     license=pypi_license(info),
                     last_update=max((x.get("upload_time_iso_8601") or "" for x in obj.get("urls") or []),
                                     default="") or None)]

    def npm(self, query):
        url = "https://registry.npmjs.org/-/v1/search?" + urlencode(dict(text=query, size=self.limit))
        data = self.request("npm", url)
        hits = []
        for obj in data.get("objects", []):
            p = obj.get("package") or {}
            link = (p.get("links") or {}).get("npm")
            if link and p.get("name"):
                hits.append(dict(name=p["name"], package_name=p["name"], url=link, kind="library",
                                 version=p.get("version"), license=p.get("license"),
                                 last_update=p.get("date"), description=p.get("description")))
        return hits

    def web(self, query):
        self.pace("web")
        answer = self.model("web", {"query": query})
        return [dict(name=r["title"], url=r["url"], description=r["summary"], kind="article")
                for r in answer.get("results", []) if isinstance(r, dict)
                and all(isinstance(r.get(k), str) and r[k].strip() for k in ("title", "summary", "url"))
                and valid_url(r["url"])]
