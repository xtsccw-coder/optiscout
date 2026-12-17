#!/usr/bin/env python3
"""生成 optiscout 静态公开词表（optiscout/vocab_data.json）。

仅在离线维护词表时手动运行，optiscout 运行时绝不联网拉取词表。
数据来源：
1. 当前 Python 标准库模块名（sys.stdlib_module_names）与安全模块公开函数/类名/内建类型方法；
2. PyPI 30 天下载量榜单（hugovk/top-pypi-packages）；
3. npm 官方 registry 热度排行（registry.npmjs.org/-/v1/search）；
4. 人工维护的常见跨语言技术词（CORE_TECH）。
"""
from __future__ import annotations

import builtins
import importlib
import inspect
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "optiscout" / "vocab_data.json"

PYPI_TOP_URL = "https://hugovk.github.io/top-pypi-packages/top-pypi-packages-30-days.min.json"
PYPI_TOP_LIMIT = 5000

NPM_SEARCH_URL = "https://registry.npmjs.org/-/v1/search"
NPM_BUCKETS = (
    "keywords:javascript",
    "keywords:typescript",
    "keywords:node",
    "keywords:react",
    "keywords:vue",
    "keywords:cli",
    "keywords:http",
    "keywords:testing",
    "keywords:express",
    "keywords:eslint",
    "keywords:webpack",
    "keywords:vite",
    "keywords:css",
    "keywords:database",
    "keywords:async",
    "keywords:parser",
    "keywords:utility",
    "keywords:build",
    "keywords:logging",
    "keywords:security",
)
NPM_PER_BUCKET = 250
NPM_MAX_PACKAGES = 3500

PACKAGE_RE = re.compile(r"^(?:@[a-z0-9][a-z0-9._-]*/)?[a-z0-9][a-z0-9._-]*$")
IPV4_RE = re.compile(r"^(?:\d+\.){3}\d+$")

# 绝对禁止进入公开词表的词（密钥关键字、常见私有名占位词、以及公共仓敏感字）
BLOCKED_EXACT = {
    "token", "secret", "password", "passwd", "bearer", "api_key", "api-key", "apikey",
    "credential", "credentials", "auth_token", "auth-token", "access_token", "access-token",
    "refresh_token", "refresh-token", "client_secret", "client-secret", "private_key",
    "private-key", "secret_key", "secret-key", "access_key", "access-key", "authorization",
    "radar", "alice", "bob", "charlie", "someone", "unknownword", "internal", "private",
    "personal", "confidential", "company", "corp", "hidden", "localhost",
    "foo", "bar", "baz", "qux", "demo", "sample",
}
BLOCKED_SUBSTRINGS = ("cock" + "pit",)

# 精选核心技术词（同时用于从私有仓库名拆词时区分通用技术词 vs 私有项目词）
CORE_TECH = sorted(set("""
python python3 javascript typescript rust golang go java kotlin swift ruby php c cplusplus cpp csharp
html css sql shell powershell lua dart scala docker markdown json yaml toml xml csv sqlite
vscode chrome chromium obsidian claude code plugin extension browser editor cli command line
parser parsing parse argument arguments positional argparse click typer docopt fire config configuration
cache caching memoization memoizing lru lfu ttl functools cachetools diskcache redis cached dedup deduplication
deduplicate unique list set ordered preserve order dict itertools collections algorithm linear
complexity efficient optimization performance benchmark benchmarking profiling memory latency speed scalable
overhead arithmetic trivial baseline
retry retries backoff exponential jitter tenacity stamina urllib3 requests httpx timeout async
asyncio parallel concurrent concurrency queue threading process subprocess logging rich
pytest unittest testing test tests coverage validation validate schema pydantic jsonschema packaging npm
pypi library libraries framework frameworks implementation alternative alternatives open source tools tool toolkit project
quality analysis static analyzer lint refactor review audit formatter report automation
github git diff search repository dependency dependencies license spdx comparison features
web api http server client streaming database data file path pathlib filesystem watcher
terminal commandline text tokenizer regex fuzzy matching index indexing duplicate detection
standard stdlib built in native standard-library best practices example examples pattern patterns
node react vue angular vite webpack eslint prettier express fastapi flask django pandas numpy
cargo clap serde tokio rayon lodash commander yargs p-retry lru-cache fast-deep-equal
compression serialization image processing resize pillow task runner scheduling progress
bar plugin development developer productivity notes knowledge management dashboard docs
documentation generation monitoring metrics trace tracing errors error handling logger debug
security secrets redaction sanitization privacy offline local model agent ai llm prompt
optimization optimizer codebase software improvement workflow management version control
websocket websockets electron app pytorch torch inference actions sqlalchemy aiohttp orjson loguru
axios zod anyhow dev nextjs next.js nestjs polars duckdb uvicorn celery playwright vitest prisma
drizzle tailwindcss tauri axum gin cobra grpc protobuf graphql oauth jwt sse mcp rag onnx vllm
https ssh www gitlab bitbucket gitee codeberg gitops devops automation workflows ci cd deployment
pip pipx uv rye pdm poetry setuptools hatch wheel twine virtualenv conda tox nox pipenv
black ruff pylint pyright mypy isort flake8 pyflakes pycodestyle pre-commit pyproject sphinx mkdocs
pydantic-settings pydantic_settings zope.interface attrs cattrs msgspec dataclasses marshmallow
typing typing-extensions dataclasses-json pyyaml tomli ruamel.yaml jsonlines jsonpath json5 rapidjson
ujson ijson simplejson xmltodict lxml defusedxml beautifulsoup4 bs4 html5lib scrapy selenium mechanize
urllib urllib.parse urllib.request httpcore h11 h2 h3 http2 http3 aiofiles aiomysql asyncpg psycopg
psycopg2 pymongo pymysql peewee tortoise-orm alembic sqlmodel databases mysql sqlite3 postgresql postgres
mariadb mongodb elasticsearch opensearch meilisearch typesense memcached aioredis hiredis lmdb leveldb
multiprocessing concurrent.futures trio anyio twisted gevent greenlet
starlette sanic tornado bottle pyramid falcon werkzeug gunicorn hypercorn uwsgi django-rest-framework
django-ninja jinja2 mako quart socketio websocket-client websocket-server paramiko fabric watchdog
dateutil python-dateutil pytz zoneinfo pendulum arrow babel gettext locale localization i18n unicode utf8
pathlib2 glob os sys stat tempfile shutil io zipfile tarfile zlib gzip lzma bz2 zstandard brotli snappy
tqdm alive-progress tabulate colorama textual prompt-toolkit plac cement docutils python-dotenv
structlog sentry-sdk opentelemetry prometheus prometheus-client grafana jaeger zipkin elk loki telemetry
pytest-cov pytest-asyncio pytest-mock pytest-benchmark hypothesis mock responses respx freezegun factory-boy faker nose
pyperf timeit cprofile tracemalloc memory-profiler psutil py-spy scalene line-profiler
joblib dask ray numba cython maturin pyo3 rustpython cpython pypy scipy matplotlib seaborn bokeh plotly
altair streamlit gradio dash jupyter notebook ipython pyarrow parquet hdf5 h5py openpyxl xlsxwriter
xlsx excel dataframe etl airflow prefect dagster spark pyspark kafka rabbitmq message broker pubsub
dramatiq apscheduler rq cron scheduler queueing distributed tasks pub-sub event events
opencv opencv-python scikit-learn sklearn scikit-image xgboost lightgbm catboost statsmodels
tensorflow keras gpu cuda metal rocm cpu quantization gguf ggml llama llama.cpp llama-cpp-python ollama
transformers huggingface tokenizers tiktoken safetensors sentence-transformers huggingface-hub accelerate
datasets embeddings embedding vectors vector semantic similarity cosine classification extraction
onnxruntime tensorrt triton openvino optimizations batching batch context kv-cache chat completions
langchain llamaindex langgraph litellm instructor openai anthropic gemini chatbot assistant agents
retrieval augmented reranking reranker multimodal vision audio whisper speech recognition transcription
faiss faiss-cpu chromadb qdrant milvus pinecone weaviate pgvector bm25 ann hnsw annoy nltk spacy jieba
nodejs deno bun pnpm yarn npx corepack monorepo turborepo lerna nx rollup esbuild swc parcel babel
ts-node tsx tsconfig commonjs esm modules tree-shaking bundler postcss sass less css-in-js css-modules
reactjs react-dom react-native expo redux zustand mobx jotai recoil immer pinia vuex vue-router nuxt
svelte sveltekit solidjs preact lit astro remix gatsby alpinejs jquery backbone ember htmx components ui
storybook radix shadcn mui chakra bootstrap tailwind styled-components emotion daisyui design system
material grid layout accessibility a11y forms react-hook-form yup joi ajv superstruct
tanstack react-query swr router routing navigation virtualization virtual scrolling rendering canvas svg
d3 chart.js echarts three.js webgl electron-builder vitepress docusaurus mdx marked highlight.js shiki
jest mocha jasmine chai sinon cypress puppeteer testing-library jsdom happy-dom supertest msw ava
fastify koa hapi hono @nestjs/core @nestjs/common socket.io ws expressjs cors middleware helmet morgan
winston pino consola undici got ky node-fetch fetch cheerio js-yaml minimist meow chalk ora
inquirer execa cross-spawn fast-glob chokidar fs-extra dotenv semver date-fns dayjs luxon
moment uuid nanoid ramda rxjs lodash-es immutable debounce throttle debounce-promise p-limit p-queue
bluebird sequelize typeorm knex mongoose drizzle-orm ioredis bullmq sharp jimp multer form-data
jsonwebtoken passport bcrypt argon2 crypto cryptography tls ssl encryption hash hashing sha256 checksum
crates clippy rustfmt rustup rust-analyzer tokio-util futures async-std smol mio crossbeam
parking_lot dashmap hashbrown indexmap smallvec bytes once_cell lazy_static thiserror eyre
env_logger tracing-subscriber serde_json serde_yaml bincode rmp-serde chrono time rand walkdir
notify globset nom pest syn quote proc-macro unicode-segmentation strsim indicatif dialoguer crossterm
ratatui reqwest hyper tower tower-http actix-web warp rocket tonic prost sqlx diesel rusqlite sled
gorm sqlc fiber chi echo gorilla mux goroutines channels sync context net
viper zap zerolog testify logrus wire fx buf grpc-go protobuf-go gofmt golangci-lint go-redis go-kit
jvm gradle maven spring spring-boot jackson guava lombok junit mockito netty ktor akka
dotnet asp.net fsharp nuget blazor entity core wpf winui maui swiftui mobile ios android
flutter desktop windows linux macos unix posix win32 wsl bash zsh fish make cmake gcc
clang llvm wasm webassembly zig elixir erlang haskell ocaml perl r matlab julia groovy rails
laravel symfony composer wordpress kubernetes k8s podman containers compose helm terraform ansible nginx
caddy apache proxy load balancing cdn dns networking tcp udp sockets pagination rest restful
openapi swagger rpc json-rpc mqtt oauth2 oidc authentication session headers cookies
backpressure asynchronous synchronous multithreading parallelism event-loop
lock locks mutex semaphore deadlock race conditions atomic shared zero-copy mmap buffer
throughput bandwidth scalability benchmarks microbenchmark
invalidation eviction least recently used bloom filter trie heap heapq deque bisect sorting
quicksort mergesort binary constant quadratic array arrays map hashmap dictionary hashset
generators iterator iteration recursion dynamic programming graph tree trees nodes
bfs dfs shortest diff patch dedupe rapidfuzz difflib levenshtein distance minhash
ast syntax lexer grammar tree-sitter lsp language protocol plugins extensions
flags args options settings environment portable standalone installer update release
migration compatibility package registry manager lockfile lockfiles build buildkit
linting type checking static-analysis test-driven-development unit integration e2e
mocking fixture fixtures snapshot snapshots property-based regression stress load reproducible deterministic
observability structured logs log rotation exception fallback graceful shutdown recovery circuit
breaker ratelimit limiter rate limiting idempotency resilience synchronization incremental
scanner comparison comparator changelog changelogs changelog-generator versioning
repositories code-review collaboration notifications alert
utility utilities composable extensible decorator decorators generic parametrize parametrization
maxsize hit hits miss misses info clear sleep expected behavior signed integer integers
str int float bool tuple frozenset bytearray memoryview range slice enumerate zip
membership time-complexity space-complexity
more-itertools unique_everseen
""".lower().split()))

# 安全可导入的标准库模块（用于反射提取公开函数、类名与常用方法，跳过带副作用的 GUI/交互模块）
SAFE_STDLIB_INSPECT = (
    "abc", "argparse", "array", "ast", "asyncio", "base64", "bisect", "builtins",
    "calendar", "codecs", "collections", "collections.abc", "concurrent.futures",
    "configparser", "contextlib", "copy", "csv", "ctypes", "dataclasses", "datetime",
    "decimal", "difflib", "email", "enum", "errno", "fnmatch", "fractions", "functools",
    "gc", "getopt", "getpass", "glob", "graphlib", "gzip", "hashlib", "heapq", "hmac",
    "html", "http", "http.client", "http.server", "importlib", "inspect", "io",
    "ipaddress", "itertools", "json", "keyword", "linecache", "locale", "logging",
    "lzma", "math", "mimetypes", "mmap", "multiprocessing", "numbers", "operator",
    "os", "os.path", "pathlib", "pickle", "pkgutil", "platform", "posixpath", "pprint",
    "profile", "cProfile", "pstats", "queue", "random", "re", "reprlib", "sched",
    "secrets", "select", "selectors", "shelve", "shlex", "shutil", "signal", "socket",
    "socketserver", "sqlite3", "ssl", "stat", "statistics", "string", "struct",
    "subprocess", "sys", "sysconfig", "tarfile", "tempfile", "textwrap", "threading",
    "time", "timeit", "tomllib", "trace", "traceback", "tracemalloc", "types", "typing",
    "unicodedata", "unittest", "unittest.mock", "urllib", "urllib.parse", "urllib.request",
    "uuid", "venv", "warnings", "weakref", "xml", "xml.etree.ElementTree", "zipfile",
    "zlib", "zoneinfo",
)

# 常用内建类型与标准库热点属性/方法（如 dict.fromkeys、lru_cache 的 cache_info / cache_clear）
EXTRA_STDLIB_SYMBOLS = (
    "dict.fromkeys", "str.isdecimal", "str.isdigit", "str.isnumeric", "str.removeprefix",
    "str.removesuffix", "str.splitlines", "str.startswith", "str.endswith",
    "functools.lru_cache", "functools.cache", "functools.cached_property", "functools.partial",
    "functools.wraps", "functools.reduce", "functools.singledispatch",
    "cache_info", "cache_clear", "cache_parameters",
    "unittest.mock.patch", "unittest.mock.mock", "unittest.mock.magicmock",
    "os.path.join", "os.path.exists", "os.path.isdir", "os.path.isfile",
    "pathlib.path", "collections.deque", "collections.counter", "collections.defaultdict",
    "collections.ordereddict", "collections.namedtuple", "collections.chainmap",
    "itertools.chain", "itertools.islice", "itertools.groupby", "itertools.batched",
    "itertools.pairwise", "itertools.product", "itertools.combinations", "itertools.permutations",
    "argparse.argumentparser", "time.sleep", "time.monotonic", "time.perf_counter",
    "sys.argv", "sys.stdin", "sys.stdout", "sys.stderr",
    "json.loads", "json.dumps", "re.compile", "re.search", "re.match", "re.fullmatch", "re.sub",
    "asyncio.run", "asyncio.gather", "asyncio.create_task", "asyncio.taskgroup",
    "subprocess.run", "subprocess.popen", "dataclasses.dataclass", "dataclasses.field",
    "typing.protocol", "typing.typeddict", "typing.annotated", "typing.literal",
    "fromkeys", "isdecimal", "isdigit", "isnumeric", "removeprefix", "removesuffix",
    "splitlines", "startswith", "endswith", "setdefault", "popitem", "extendleft", "appendleft",
    "popleft", "most_common", "asdict", "astuple", "iterdir", "rglob", "read_text", "write_text",
    "read_bytes", "write_bytes", "is_file", "is_dir", "is_relative_to", "with_suffix", "with_name",
    "argumentparser", "add_argument", "parse_args", "parse_known_args", "add_subparsers",
)


def _allowed_token(term: str, *, min_len: int = 2) -> bool:
    t = term.strip().casefold()
    if len(t) < min_len or len(t) > 100 or ".." in t or IPV4_RE.fullmatch(t):
        return False
    if not PACKAGE_RE.fullmatch(t):
        return False
    if t in BLOCKED_EXACT:
        return False
    if any(sub in t for sub in BLOCKED_SUBSTRINGS):
        return False
    return True


def collect_stdlib() -> tuple[list[str], list[str]]:
    modules: set[str] = set()
    for name in sys.stdlib_module_names:
        if name.startswith("_") or name in ("antigravity", "this", "test"):
            continue
        if _allowed_token(name, min_len=2):
            modules.add(name.casefold())

    symbols: set[str] = set()
    for mod_name in SAFE_STDLIB_INSPECT:
        try:
            mod = importlib.import_module(mod_name)
        except Exception:
            continue
        exported = getattr(mod, "__all__", None)
        names = exported if isinstance(exported, (list, tuple, set)) else dir(mod)
        for attr in names:
            if not isinstance(attr, str) or attr.startswith("_"):
                continue
            try:
                obj = getattr(mod, attr)
            except Exception:
                continue
            if not (inspect.isfunction(obj) or inspect.isbuiltin(obj) or inspect.isclass(obj)
                    or inspect.ismethoddescriptor(obj) or callable(obj)):
                continue
            low = attr.casefold()
            if _allowed_token(low, min_len=3):
                symbols.add(low)
            # 收集内建容器和字符串的公开方法名（如 dict.fromkeys -> fromkeys）
            if mod_name == "builtins" and inspect.isclass(obj) and obj in (
                    dict, list, set, frozenset, tuple, str, bytes, bytearray, int, float):
                for mname in dir(obj):
                    if not mname.startswith("_") and _allowed_token(mname, min_len=3):
                        symbols.add(mname.casefold())
                        qualified = f"{obj.__name__}.{mname}".casefold()
                        if _allowed_token(qualified, min_len=4):
                            symbols.add(qualified)

    for extra in EXTRA_STDLIB_SYMBOLS:
        if _allowed_token(extra, min_len=3):
            symbols.add(extra.casefold())
    # 确保不包含模块集合里已经有的词（保持分区整洁）
    symbols -= modules
    return sorted(modules), sorted(symbols)


def fetch_json(url: str, timeout: int = 20) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "optiscout-vocab-builder/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def collect_pypi(limit: int = PYPI_TOP_LIMIT) -> tuple[list[str], str]:
    data = fetch_json(PYPI_TOP_URL)
    rows = data.get("rows", [])
    packages: set[str] = set()
    for row in rows[:limit]:
        name = str(row.get("project", "")).strip().casefold()
        if _allowed_token(name, min_len=3):
            packages.add(name)
    return sorted(packages), str(data.get("last_update") or "")


def collect_npm(max_packages: int = NPM_MAX_PACKAGES) -> list[str]:
    scored: dict[str, float] = {}
    for bucket in NPM_BUCKETS:
        params = urllib.parse.urlencode({
            "text": bucket,
            "size": NPM_PER_BUCKET,
            "quality": "0",
            "maintenance": "0",
            "popularity": "1.0",
        })
        try:
            data = fetch_json(f"{NPM_SEARCH_URL}?{params}")
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            continue
        for obj in data.get("objects", []):
            pkg = obj.get("package") or {}
            name = str(pkg.get("name", "")).strip().casefold()
            if not _allowed_token(name, min_len=3):
                continue
            score = float((obj.get("score") or {}).get("detail", {}).get("popularity") or 0.0)
            if score > scored.get(name, -1.0):
                scored[name] = score
    ranked = sorted(scored, key=lambda n: (-scored[n], n))[:max_packages]
    return sorted(ranked)


def main() -> int:
    core = sorted(t for t in CORE_TECH if _allowed_token(t, min_len=1))
    stdlib_modules, stdlib_symbols = collect_stdlib()
    pypi_packages, pypi_updated = collect_pypi()
    npm_packages = collect_npm()

    payload = {
        "schema_version": 1,
        "generated_at": date.today().isoformat(),
        "python_version": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        "sources": {
            "core_tech": "curated technical vocabulary in tools/build_vocab.py",
            "python_stdlib": f"Python {sys.version_info.major}.{sys.version_info.minor} sys.stdlib_module_names + inspect",
            "pypi_packages": f"{PYPI_TOP_URL} (top {PYPI_TOP_LIMIT}, dataset updated: {pypi_updated or 'unknown'})",
            "npm_packages": f"{NPM_SEARCH_URL} (popularity-ranked across {len(NPM_BUCKETS)} ecosystem buckets, top {NPM_MAX_PACKAGES})",
        },
        "counts": {
            "core_tech": len(core),
            "stdlib_modules": len(stdlib_modules),
            "stdlib_symbols": len(stdlib_symbols),
            "pypi_packages": len(pypi_packages),
            "npm_packages": len(npm_packages),
        },
        "core_tech": core,
        "stdlib_modules": stdlib_modules,
        "stdlib_symbols": stdlib_symbols,
        "pypi_packages": pypi_packages,
        "npm_packages": npm_packages,
    }
    OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    total_unique = len(set(core) | set(stdlib_modules) | set(stdlib_symbols) | set(pypi_packages) | set(npm_packages))
    print(f"Wrote {OUTPUT} ({OUTPUT.stat().st_size} bytes)")
    print("Counts:", payload["counts"], "Total unique:", total_unique)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
