"""只读公开检索。每个实际请求单独限速，缓存按来源、查询和检索参数隔离。"""
import base64
import gzip
import hashlib
import io
import json
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
import os
import re
import shutil
import time
import urllib.error
import urllib.request
import zlib
from urllib.parse import quote, urlencode

from .backends import NoRedirect
from .common import ID_RE, check_path, digest, read, save, write_lock
from .privacy import PACKAGE, redact, safe_data, valid_url
from .winutil import expand, run_process

HEADER_KEYS = {"etag", "x-ratelimit-remaining", "x-ratelimit-reset", "retry-after"}


def _repo_name(name):
    if not isinstance(name, str) or not re.fullmatch(r"[\w.-]+/[\w.-]+", name) or ".." in name:
        raise ValueError("仓库名称无效")
    return name


def _verified(row):
    safe = valid_url(row.get("url")) and row.get("link_safe") is not False and row.get("status", "verified") == "verified"
    return safe_data(dict(row, status="verified" if safe else "unverified", link_safe=safe))



def response_headers(response):
    return {k.lower(): v for k, v in (response.headers or {}).items() if k.lower() in HEADER_KEYS}


def fetch_json(url, timeout, etag=None) -> tuple[dict | None, dict, int]:
    headers = {"User-Agent": "optiscout/0.1", "Accept": "application/json"}
    pypi = url.startswith("https://pypi.org/pypi/")
    if pypi:
        headers["Accept-Encoding"] = "gzip"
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
            # PyPI 的完整发布历史可能超过 5 MB。传输与解压分别设上限。
            if pypi and response.headers.get("Content-Encoding", "").lower() == "gzip":
                try:
                    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
                        raw = stream.read(12_000_001)
                except (OSError, EOFError, zlib.error) as exc:
                    raise ValueError("PyPI 压缩响应不完整或格式有误") from exc
                if len(raw) > 12_000_000:
                    raise ValueError("PyPI 解压后响应过大")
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



def _seconds(value, default=0):
    try:
        return max(0, int(value))
    except (TypeError, ValueError, OverflowError):
        return default


class RateLimiter:
    """共享请求时刻。长时间冷却交给下一轮，避免长时间占用进程。"""
    def __init__(self, record_root, *, clock=time.time, sleeper=time.sleep, max_wait=10):
        self.path = check_path(Path(expand(record_root)).resolve()) / "_projects" / "_rate_limit.json"
        self.clock, self.sleeper, self.max_wait = clock, sleeper, max_wait

    def _load(self):
        return read(self.path)["providers"] if self.path.exists() else {}

    def acquire(self, key, interval):
        start = elapsed = self.clock()
        while True:
            with write_lock(self.path.parent):
                state = self._load()
                row = state.setdefault(key, {})
                now = max(elapsed, self.clock())
                due = max(row.get("last_call", now - interval) + interval,
                          row.get("reset_at", 0) if row.get("limited") else 0)
                if due <= now:
                    row.update(last_call=now, limited=False)
                    save(self.path, providers=state)
                    return
                if due - start > self.max_wait:
                    raise TimeoutError("接口限流冷却中")
            # 等待时不占用其它接口的锁。醒来后重新检查并发请求和最新冷却时间。
            self.sleeper(due - now)
            elapsed = due

    def update(self, key, headers, status):
        headers = {k.lower(): v for k, v in headers.items()}
        remaining = _seconds(headers.get("x-ratelimit-remaining"), None)
        now = self.clock()
        reset = _seconds(headers.get("x-ratelimit-reset"))
        retry = headers.get("retry-after")
        if retry:
            try:
                reset = max(reset, now + int(retry))
            except (TypeError, ValueError):
                try:
                    reset = max(reset, parsedate_to_datetime(retry).timestamp())
                except (TypeError, ValueError, OverflowError):
                    pass
        limited = remaining == 0 or status in (403, 429) or bool(retry)
        if limited and reset <= now:
            reset = now + 60
        with write_lock(self.path.parent):
            state = self._load()
            row = state.setdefault(key, {})
            if row.get("limited") and row["reset_at"] > now:
                limited, reset = True, max(reset, row["reset_at"])
            row.update(remaining=remaining, reset_at=reset, limited=limited)
            save(self.path, providers=state)


def readme_hash(text):
    lines = text.splitlines()
    selected = []
    depth = 0
    for line in lines:
        heading = re.match(r"^\s*(#{1,6})\s+(.+)", line)
        if heading:
            if depth and len(heading[1]) <= depth:
                break
            if not depth and re.search(r"features|highlights|what['’]s new|功能|特性", heading[2], re.I):
                depth = len(heading[1])
                continue
        if depth:
            selected.append(line)
    if not selected:
        selected = [line for line in lines[:100] if re.match(r"^\s*(?:[-*+]|\d+\.)\s", line)]
    content = " ".join(safe_data("\n".join(selected)).casefold().split())
    return hashlib.sha256(content.encode()).hexdigest()[:16] if content else None


def _timestamp(clock):
    return datetime.fromtimestamp(clock(), timezone.utc).isoformat()


def _cache_write(path, provider, query, results, headers, clock, previous=None, unchanged=False):
    old = previous or {}
    history = old.get("history", [])
    if old and not unchanged and old.get("results") != results:
        history = [*history[-2:], {k: old.get(k) for k in ("fetched_at", "etag", "results")}]
    checked = _timestamp(clock)
    headers = {k.lower(): v for k, v in headers.items() if k.lower() in HEADER_KEYS}
    entry = safe_data(dict(provider=provider, query=query, checked_at=checked,
                           fetched_at=old["fetched_at"] if unchanged else checked, etag=headers.get("etag"),
                           headers=headers, results=results, history=history))
    save(path, **entry)
    return entry


class Search:
    def __init__(self, cfg, folder, sanitizer, model, offline=False, dry=False, fake_web=False, on_query=None,
                 *, record_root=None, project_key=None, clock=time.time, sleeper=time.sleep, refresh=False,
                 web_identity=None):
        self.clock, self.sleeper, self.refresh = clock, sleeper, refresh
        self.rate = RateLimiter(record_root, clock=clock, sleeper=sleeper) if record_root else None
        self.cache_dir = folder / "search_cache"
        if record_root and project_key:
            if not ID_RE.fullmatch(project_key):
                raise ValueError("项目键无效")
            self.cache_dir = self.rate.path.parent / project_key / "search_cache"
        self.cfg, self.folder, self.sanitizer = cfg, folder, sanitizer
        self.model, self.offline, self.dry = model, offline, dry
        self.fake_web = fake_web
        self.web_identity = web_identity
        self.on_query = on_query
        self.last_headers = {}
        self.last, self.blocked, self.queries = {}, set(), []
        self.limit = min(10, max(1, cfg["limit"]))
        self.timeout = cfg["timeout"]
        self.providers = dict(github=self.github, pypi=self.pypi, npm=self.npm, web=self.web,
                              crates=self.crates, go=self.go)

    def _headers(self, key, headers, status):
        provider = "github" if key.startswith("github") else key
        self.last_headers[provider] = headers
        if status in (403, 429):
            self.blocked.add(provider)
        if self.rate:
            self.rate.update(key, headers, status)

    def request(self, provider, url):
        self.pace(provider)
        try:
            data = get_json(url, self.timeout)
        except urllib.error.HTTPError as exc:
            self._headers(provider, response_headers(exc), exc.code)
            raise
        self._headers(provider, getattr(data, "headers", {}), 200)
        return data

    def pace(self, provider):
        base = "github" if provider.startswith("github") else provider
        gap = max({"github": 6, "github_gh": 2, "github_code": 6}.get(provider, .1),
                  float(self.cfg["interval"].get(base, 1)))
        if self.rate:
            self.rate.acquire(provider, gap)
            return
        delay = self.last.get(provider, -gap) + gap - self.clock()
        if delay > 0:
            self.sleeper(delay)
        self.last[provider] = self.clock()

    def query(self, provider, raw, target, *, check_quality=False, scope=None):
        if provider not in self.providers:
            raise ValueError("搜索后端不存在")
        query, reasons = self.sanitizer.clean(raw)
        if provider == "pypi" and (query != raw.lower().strip() or not re.fullmatch(r"[a-z0-9][a-z0-9._-]*", query)):
            query = ""
            reasons.append("PyPI 仅核实完整的单一包名")
        elif provider != "pypi" and check_quality and query:
            quality = self.sanitizer.assess_quality(
                raw, query, scope=scope or ("project" if target == "project" else "candidate")
            )
            if quality:
                query = ""
                reasons = sorted(set(reasons + quality))
        entry = dict(target=target, provider=provider, raw=redact(raw), query=query, reasons=reasons, status="中断")
        self.queries.append(entry)
        if self.on_query:
            self.on_query(provider, query)
        if not query:
            entry["status"] = "已拦截"
            return []
        simulated = self.fake_web if provider == "web" else "fixtures" in self.cfg
        identity = [self.web_identity] if provider == "web" else []
        key = digest([provider, query, self.limit, self.cfg.get("code"), self.cfg.get("fixtures"), simulated, *identity])
        cache = self.folder / "search_cache" / f"{key}.json"
        shared_key = digest(["query", provider, query, self.limit, self.cfg.get("code"), simulated, *identity])
        shared = self.cache_dir / f"{shared_key}.json"
        if simulated:
            shared = cache
        try:
            prior = read(shared) if shared.is_file() and not shared.is_symlink() else {}
        except (OSError, ValueError):
            prior = {}
        if self.dry:
            entry["status"] = "预演"
            if provider == "web":
                self.model("web", {"query": query})
            return []
        def usable(path):
            try:
                if self.refresh or not path.is_file() or path.is_symlink():
                    return False
                ttl = int(self.cfg.get("cache_ttl", 604800))
                stamp = read(path).get("checked_at")
                checked = datetime.fromisoformat(stamp).timestamp() if stamp else path.stat().st_mtime
                return ttl > 0 and self.clock() - checked <= ttl
            except (OSError, ValueError, TypeError, OverflowError):
                return False
        if usable(cache):
            data = read(cache)
            if data.get("provider") == provider and data.get("query") == query:
                self.last_headers[provider] = data.get("headers", {})
                entry["status"] = "缓存"
                return data["results"]
        if (not simulated and not self.offline and prior and prior.get("provider") == provider
                and prior.get("query") == query and not prior.get("simulated") and usable(shared)):
            entry["status"] = "缓存"
            return prior["results"]
        if self.offline and not simulated and prior and not self.refresh:
            entry["status"] = "缓存"
            return [dict(hit, status="unverified", link_safe=False) for hit in prior["results"]]
        if provider in self.blocked or (self.offline and not simulated):
            entry["status"] = "已跳过"
            return []
        try:
            if simulated and provider != "web":
                results = self.cfg["fixtures"].get(provider, {}).get(query, [])
            else:
                results = self.providers[provider](query)
            results = [_verified(r) for r in results if isinstance(r, dict) and valid_url(r.get("url"))]
            results = results[:self.limit]
            if simulated:
                save(cache, simulated=True, provider=provider, query=query, results=results, headers={})
            else:
                row = _cache_write(shared, provider, query, results, self.last_headers.get(provider, {}), self.clock, prior)
                if shared != cache:
                    save(cache, simulated=False, **row)
                    self.trim_cache()
            entry["status"] = "模拟" if simulated else "已查询"
            return results
        except urllib.error.HTTPError as exc:
            if exc.code in (403, 429):
                self.blocked.add(provider)
            entry["status"] = f"HTTP {exc.code}"
        except (OSError, ValueError, KeyError, AttributeError, IndexError, TypeError) as exc:
            entry["status"] = f"检索失败（{type(exc).__name__}）"
        return []

    def trim_cache(self):
        limit = self.cfg.get("cache_limit", 500)
        if type(limit) is not int or limit < 1:
            return
        try:
            rows = [p for p in self.cache_dir.glob("*.json") if re.fullmatch(r"[a-f0-9]{64}", p.stem)
                    and p.is_file() and not p.is_symlink()]
            for path in sorted(rows, key=lambda p: p.stat().st_mtime_ns, reverse=True)[limit:]:
                if read(path).get("query"):
                    path.unlink(missing_ok=True)
        except (ValueError, OSError):
            pass

    def github(self, query):
        gh = shutil.which("gh")
        env = dict(os.environ, GH_HOST="github.com", GH_PROMPT_DISABLED="1",
                   GH_NO_UPDATE_NOTIFIER="1", GH_NO_EXTENSION_UPDATE_NOTIFIER="1")

        def cli(*args):
            key = "github_code" if args[:2] == ("search", "code") else "github_gh"
            self.pace(key)
            r = run_process([gh, *args], env=env, timeout=self.timeout)
            if r.returncode:
                if re.search("rate limit|HTTP (403|429)", r.stderr, re.I):
                    headers = {k.lower(): v.strip() for line in r.stdout.splitlines()
                               for k, _, v in [line.partition(":")] if k.lower() in HEADER_KEYS}
                    self._headers(key, headers, 429)
                code = re.search(r"HTTP (403|404|429|451)", r.stderr)
                if code:
                    raise urllib.error.HTTPError("https://api.github.com", int(code[1]), "gh 请求失败", {}, None)
                raise OSError("gh 请求失败")
            output = r.stdout.replace("\r\n", "\n")
            if args[0] == "api" and output.startswith("HTTP/"):
                while output.startswith("HTTP/"):
                    header, _, output = output.partition("\n\n")
                selected = {"etag", "x-ratelimit-remaining", "x-ratelimit-reset", "retry-after"}
                self.last_headers["github"] = {
                    k.lower(): v.strip() for line in header.splitlines() for k, _, v in [line.partition(":")]
                    if k.lower() in selected}
                self._headers(key, self.last_headers["github"], 200)
            return json.loads(output)

        def api(path):
            if gh:
                return cli("api", "--include", "--hostname", "github.com", path)
            return self.request("github", "https://api.github.com/" + path)

        if gh:
            try:
                names = [r["fullName"] for r in cli("search", "repos", query, "--visibility", "public",
                         "--limit", str(self.limit), "--json", "fullName")]
            except TimeoutError:
                raise
            except OSError:
                if "github" in self.blocked:
                    raise
                gh = None
        metadata = {}
        if not gh:
            params = urlencode(dict(q=query + " is:public", per_page=self.limit))
            rows = api("search/repositories?" + params)["items"]
            names = [r["full_name"] for r in rows]
            metadata = {r["full_name"]: r for r in rows
                        if {"private", "stargazers_count", "default_branch", "pushed_at"} <= r.keys()}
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
                info = metadata.get(name) or api(path)
            except urllib.error.HTTPError as exc:
                if exc.code in (404, 451):
                    continue
                raise
            if info.get("private") or info.get("visibility", "public") != "public":
                continue
            branch = info.get("default_branch")
            sha = None
            if branch and name not in metadata:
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

    def crates(self, query):
        url = "https://crates.io/api/v1/crates?" + urlencode(dict(q=query, per_page=self.limit))
        rows = self.request("crates", url).get("crates", [])
        return [dict(name=r["name"], package_name=r["name"], kind="library",
                     url="https://crates.io/crates/" + r["name"], version=r.get("max_version"),
                     last_update=r.get("updated_at"), description=r.get("description"))
                for r in rows if re.fullmatch(r"[A-Za-z0-9_-]+", r.get("name", ""))]

    def go(self, query):
        url = "https://pkg.go.dev/v1/search?" + urlencode(dict(q=query, limit=self.limit))
        rows = self.request("go", url).get("items", [])
        return [dict(name=r["packagePath"], package_name=r["packagePath"], kind="library",
                     url="https://pkg.go.dev/" + quote(r["packagePath"], safe="/"),
                     version=r.get("version"), description=r.get("synopsis"))
                for r in rows if re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9./_~-]*", r.get("packagePath", ""))
                and ".." not in r["packagePath"]]

    def web(self, query):
        self.pace("web")
        answer = self.model("web", {"query": query})
        return [dict(name=r["title"], url=r["url"], description=r["summary"], kind="article")
                for r in answer.get("results", []) if isinstance(r, dict)
                and all(isinstance(r.get(k), str) and r[k].strip() for k in ("title", "summary", "url"))
                and valid_url(r["url"])]

    def _metadata(self, provider, target, url, project, etag=None):
        path = self.cache_dir / (digest([provider, target]) + ".json")
        old = read(path) if path.is_file() else {}
        # 只有本地存在可复用的缓存正文时才发送 If-None-Match，避免孤儿 ETag 触发 304 缺少缓存。
        tag = old.get("etag") if isinstance(old.get("results"), dict) else None
        self.pace(provider)
        try:
            data, headers, status = fetch_json(url, self.timeout, etag=tag)
        except urllib.error.HTTPError as exc:
            self._headers(provider, response_headers(exc), exc.code)
            raise
        headers = {k.lower(): v for k, v in headers.items() if k.lower() in HEADER_KEYS}
        self._headers(provider, headers, status)
        if status == 304:
            if not old or tag != old.get("etag"):
                raise ValueError("304 缺少对应的本地缓存")
            results = old["results"]
            headers = {**old["headers"], **headers}
        elif status == 200:
            results = project(data)
        else:
            raise urllib.error.HTTPError(url, status, "元数据请求失败", headers, None)
        entry = _cache_write(path, provider, target, results, headers, self.clock, old, status == 304)
        return dict(entry["results"], etag=entry["etag"])

    def _fixture(self, provider, key, name):
        if self.dry:
            return {}
        fixtures = self.cfg.get("fixtures")
        if fixtures is None:
            return {} if self.offline else None
        for table in (fixtures.get("tracking", {}).get(provider, {}), fixtures.get(provider, {})):
            for identifier in (str(key), name):
                obj = table.get(identifier)
                if isinstance(obj, dict):
                    return safe_data(obj)
            for rows in table.values():
                if not isinstance(rows, list):
                    continue
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    if provider == "github":
                        matched = ((key and str(row.get("repo_id")) == str(key)) or
                                   (name and row.get("url", "").rstrip("/") == "https://github.com/" + name))
                    else:
                        matched = row.get("package_name", row.get("name")) == name
                    if matched:
                        return safe_data(row)
        return {}

    def track_github(self, repo_id=None, full_name=None, *, etag=None):
        if repo_id is not None:
            if not re.fullmatch(r"[1-9]\d*", str(repo_id)):
                raise ValueError("仓库编号无效")
            path = f"repositories/{repo_id}"
        else:
            _repo_name(full_name)
            path = "repos/" + full_name
        fixture = self._fixture("github", repo_id, full_name)
        if fixture is not None:
            if not fixture:
                return {}
            name = fixture.get("full_name") or fixture.get("url", "").split("github.com/")[-1] or full_name
            _repo_name(name)
            return _verified(dict(fixture, full_name=name, kind="repo", url="https://github.com/" + name))
        base = "https://api.github.com/"

        def repository(obj):
            if obj.get("private") or obj.get("visibility", "public") != "public":
                raise ValueError("拒绝跟踪非公开仓库")
            name = _repo_name(obj["full_name"])
            return dict(repo_id=obj.get("id", repo_id), full_name=name, name=name, kind="repo",
                        url="https://github.com/" + name, archived=obj.get("archived", False),
                        license=(obj.get("license") or {}).get("spdx_id"), stars=obj.get("stargazers_count"),
                        last_update=obj.get("pushed_at"), pushed_at=obj.get("pushed_at"),
                        default_branch=obj.get("default_branch"), pinned_sha=obj.get("pinned_sha"))

        row = self._metadata("github", path, base + path, repository, etag)

        def extra(suffix, project):
            try:
                return self._metadata("github", path + suffix, base + "repos/" + row["full_name"] + suffix, project)
            except urllib.error.HTTPError as exc:
                if exc.code != 404:
                    raise
                return {}

        release = extra("/releases/latest", lambda obj: dict(version=obj.get("tag_name"),
                        tag_name=obj.get("tag_name"), published_at=obj.get("published_at")))
        row.update({k: v for k, v in release.items() if k != "etag"})
        if row["default_branch"]:
            head = extra("/git/ref/heads/" + quote(row["default_branch"], safe="/"),
                         lambda obj: dict(pinned_sha=obj["object"]["sha"]))
            row["pinned_sha"] = head.get("pinned_sha") or row["pinned_sha"]
        if not row.get("version"):
            row["version"] = row.get("pinned_sha") or row.get("pushed_at")
        if self.cfg.get("track_readme", False):
            def _decode_readme(obj):
                if (not isinstance(obj, dict) or obj.get("encoding", "base64") != "base64"
                        or not isinstance(obj.get("content"), str)):
                    return dict(readme_hash=None)
                try:
                    raw = base64.b64decode("".join(obj["content"].split()), validate=True)
                except ValueError:
                    return dict(readme_hash=None)
                return dict(readme_hash=readme_hash(raw.decode("utf8", "replace")))

            doc = extra("/readme", _decode_readme)
            row.update(readme_hash=doc.get("readme_hash"), readme_etag=doc.get("etag"))
        return _verified(row)

    def track_pypi(self, package_name, *, etag=None):
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*", package_name) or ".." in package_name:
            raise ValueError("PyPI 仅核实完整的单一包名")
        fixture = self._fixture("pypi", package_name, package_name)
        if fixture is not None:
            return _verified(dict(fixture, kind="library", package_name=package_name,
                             url=f"https://pypi.org/project/{package_name}/")) if fixture else {}

        def project(obj):
            info = obj["info"]
            return dict(name=info["name"], version=info["version"], package_name=package_name,
                        kind="library", url=f"https://pypi.org/project/{package_name}/",
                        license=pypi_license(info), summary=info.get("summary"),
                        last_update=max((x.get("upload_time_iso_8601") or "" for x in obj.get("urls") or []),
                                        default="") or None)

        url = f"https://pypi.org/pypi/{package_name}/json"
        return _verified(self._metadata("pypi", package_name, url, project, etag))

    def track_npm(self, package_name, *, etag=None):
        if not PACKAGE.fullmatch(package_name) or ".." in package_name:
            raise ValueError("npm 包名无效")
        fixture = self._fixture("npm", package_name, package_name)
        url = "https://www.npmjs.com/package/" + package_name
        if fixture is not None:
            return _verified(dict(fixture, kind="library", package_name=package_name, url=url,
                                  archived=bool(fixture.get("deprecated") or fixture.get("archived")))) if fixture else {}
        endpoint = "https://registry.npmjs.org/" + quote(package_name, safe="") + "/latest"
        return _verified(self._metadata("npm", package_name, endpoint, lambda obj: dict(
            name=package_name, package_name=package_name, kind="library", version=obj["version"],
            license=obj.get("license"), deprecated=obj.get("deprecated"), archived=bool(obj.get("deprecated")),
            description=obj.get("description"), url=url), etag))

    def track_stdlib(self, ref, *, runtime_version=None):
        from .scout import is_stdlib_url
        if not is_stdlib_url(ref.get("url")) or ref.get("link_safe") is False:
            return {}
        version = re.search(r"/(\d+\.\d+)(?:/|$)", ref["url"])
        return _verified(dict(ref, runtime_version=runtime_version, doc_version=version[1] if version else None,
                              version=runtime_version or ref.get("version")))
