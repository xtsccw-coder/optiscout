"""静态公开技术词表（运行时不联网）。

由 tools/build_vocab.py 离线生成并打包至 optiscout/vocab_data.json，包含：
- 精选跨语言核心技术词（CORE_TECH）
- Python 标准库模块名（STDLIB_MODULES）及公开函数/类/内建方法名（STDLIB_SYMBOLS）
- PyPI / npm 热门包名（PYPI_PACKAGES、NPM_PACKAGES）
"""
import json
from pathlib import Path

_DATA_PATH = Path(__file__).resolve().with_name("vocab_data.json")
_DATA = json.loads(_DATA_PATH.read_text(encoding="utf-8"))

VOCAB_META = {
    "schema_version": _DATA.get("schema_version", 1),
    "generated_at": _DATA.get("generated_at", ""),
    "python_version": _DATA.get("python_version", ""),
    "sources": dict(_DATA.get("sources") or {}),
    "counts": dict(_DATA.get("counts") or {}),
}

CORE_TECH = frozenset(_DATA["core_tech"])
STDLIB_MODULES = frozenset(_DATA["stdlib_modules"])
STDLIB_SYMBOLS = frozenset(_DATA["stdlib_symbols"])
PYPI_PACKAGES = frozenset(_DATA["pypi_packages"])
NPM_PACKAGES = frozenset(_DATA["npm_packages"])

TECH = set(CORE_TECH | STDLIB_MODULES | STDLIB_SYMBOLS | PYPI_PACKAGES | NPM_PACKAGES)

# 仅剩语言名或极泛名词时，检索只会返回无关噪声
GENERIC_CANDIDATE_WORDS = frozenset("""
python python3 javascript typescript rust golang go java kotlin swift ruby php c cplusplus cpp csharp
html css sql shell powershell lua dart scala node nodejs deno bun
tool tools library libraries framework frameworks project projects package packages app apps
code script scripts module modules utility utilities helper helpers
implementation alternative alternatives open source example examples best practices
standard stdlib built in native dev software program system generic common basic simple
cli command line commandline
""".split())

GENERIC_PROJECT_WORDS = GENERIC_CANDIDATE_WORDS | frozenset("""
terminal console web api plugin plugins extension extensions
client server service bot agent backend frontend desktop mobile toolkit sdk
""".split())
