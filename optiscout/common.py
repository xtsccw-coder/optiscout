import hashlib
import json
import math
import os
import re
import time
from contextlib import contextmanager
from pathlib import Path

_MODULE = Path(__file__).resolve().parent
ROOT = _MODULE / "resources" if (_MODULE / "resources/config.default.json").is_file() else _MODULE.parent
VERSION = 1
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
SENSITIVE_DIRS = {".gemini", ".codex", ".claude", ".ssh", ".aws", ".gnupg", ".kube", ".azure"}
ROLE_FALLBACK = {"compare": "judge", "patrol_judge": "judge", "web": "scout"}
ROLE_GROUPS = {"analyst": "scout_analyst", "scout": "scout_analyst", "judge": "scout_analyst",
               "planner": "fixer", "executor": "fixer"}
ROLE_OVERRIDE_KEYS = {"model", "effort", "max_output_tokens"}


def check_path(path):
    if SENSITIVE_DIRS.intersection(part.casefold() for part in Path(path).parts):
        raise ValueError("拒绝访问敏感目录")
    return Path(path)


def number(value, label, *, integer=False, zero=False):
    valid = type(value) is int or (not integer and type(value) is float and math.isfinite(value))
    if not valid or value < 0 or (not zero and value == 0):
        raise ValueError(f"{label} 必须为{'非负' if zero else '正'}{'整数' if integer else '有限数'}")
    return value


def read(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        exc.filename = str(path)
        raise
    if not isinstance(data, dict) or type(data.get("schema_version")) is not int or data.get("schema_version") != VERSION:
        raise ValueError(f"{Path(path).name} 格式或版本不支持")
    return data


def save(path, **fields):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.{time.time_ns()}.tmp")
    try:
        tmp.write_text(json.dumps(dict(fields, schema_version=VERSION), ensure_ascii=False,
                                  indent=2, allow_nan=False) + "\n", encoding="utf-8")
        for delay in (0.02, 0.05, 0.12, None):
            try:
                tmp.replace(path)
                return
            except PermissionError:
                if delay is None or os.name != "nt":
                    raise
                time.sleep(delay)
    finally:
        tmp.unlink(missing_ok=True)


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


@contextmanager
def write_lock(directory, timeout=4):
    """串行化同一目录的读改写。只在写操作使用。"""
    directory = Path(directory).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        from .winutil import NamedMutex
        mutex = NamedMutex("Local\\optiscout-" + digest(os.path.normcase(str(directory))))
        try:
            if not mutex.acquire(timeout):
                raise TimeoutError("记录正在写入，请稍后重试")
            yield
        finally:
            mutex.close()
    else:
        import fcntl
        fd = os.open(directory, os.O_RDONLY)
        try:
            end = time.monotonic() + timeout
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= end:
                        raise TimeoutError("记录正在写入，请稍后重试")
                    time.sleep(.05)
            yield
        finally:
            os.close(fd)


def merge(base, patch):
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            merge(base[key], value)
        else:
            base[key] = value
    return base


def local_config_path(root):
    """桌面版的配置与安装文件分开，源码版保留原有位置。"""
    if (root / "desktop.json").is_file() or root == _MODULE / "resources":
        return check_path(Path.home() / ".optiscout" / "config.local.json")
    return root / "config.local.json"


def config(path=None):
    cfg = read(ROOT / "config.default.json")
    local = check_path(Path(path).resolve()) if path else local_config_path(ROOT)
    if path or local.is_file():
        patch = read(local)
        merge(cfg, patch)
        patch_imp = patch.get("improve")
        if isinstance(patch_imp, dict) and "fork_after" in patch_imp and "pivot_after" not in patch_imp:
            cfg["improve"]["pivot_after"] = patch_imp["fork_after"]
    # Internally retain task names and explicit legacy overrides for old checkpoints.
    roles = cfg["roles"]
    for task, group in ROLE_GROUPS.items():
        roles.setdefault(task, roles.get(group, roles.get(task, "none")))
    if "codex_script" in roles.values():
        cfg["backends"].setdefault("codex_script", {"via": "direct", "sandbox": "write"})
    validate_config(cfg)
    return cfg


def _validate_role_overrides(table, label):
    if table is None:
        return
    if not isinstance(table, dict):
        raise ValueError(f"{label} 必须是对象")
    for role, opts in table.items():
        if not isinstance(role, str) or not role.strip() or not isinstance(opts, dict):
            raise ValueError(f"{label}.{role} 必须是对象")
        unknown = set(opts) - ROLE_OVERRIDE_KEYS
        if unknown:
            raise ValueError(f"{label}.{role} 包含不支持的字段：{', '.join(sorted(unknown))}")
        for key in ("model", "effort"):
            if key in opts and (not isinstance(opts[key], str) or not opts[key].strip()):
                raise ValueError(f"{label}.{role}.{key} 必须为非空字符串")
        if "max_output_tokens" in opts:
            number(opts["max_output_tokens"], f"{label}.{role}.max_output_tokens", integer=True)


def resolve_role(cfg, role):
    mapped = ROLE_FALLBACK.get(role, role)
    roles = cfg["roles"]
    name = roles.get(role) or roles.get(mapped) or roles[ROLE_GROUPS[mapped]]
    return name, role_config(cfg["backends"].get(name, {}), role, cfg.get("role_options"))


def role_config(backend, role, top_roles=None):
    """缓存指纹、角色校验与实际调用共用相同的覆盖顺序。"""
    mapped = ROLE_FALLBACK.get(role, role)
    base = dict(backend)
    backend_roles = base.pop("roles", None)
    if not isinstance(backend_roles, dict):
        backend_roles = {}
    if not isinstance(top_roles, dict):
        top_roles = {}
    for source in (backend_roles, top_roles):
        for key in dict.fromkeys((ROLE_GROUPS.get(mapped, mapped), mapped, role)):
            override = source.get(key)
            if isinstance(override, dict):
                for field in ROLE_OVERRIDE_KEYS:
                    if field in override and override[field]:
                        base[field] = override[field]
    return base


def validate_config(cfg):
    roles = cfg["roles"]
    if cfg.get("review_policy", "auto") not in ("auto", "cross_family"):
        raise ValueError("review_policy 必须是 auto 或 cross_family")
    _validate_role_overrides(cfg.get("role_options"), "role_options")
    for bname, bcfg in cfg["backends"].items():
        if isinstance(bcfg, dict):
            _validate_role_overrides(bcfg.get("roles"), f"backends.{bname}.roles")
    magpie_cfg = cfg["backends"].get("magpie", {})
    if isinstance(magpie_cfg, dict) and "max_output_tokens" in magpie_cfg:
        number(magpie_cfg["max_output_tokens"], "backends.magpie.max_output_tokens", integer=True)
    for name in ("codex_exec", "codex_script"):
        if name in cfg["backends"] and cfg["backends"][name].get("sandbox", "read") not in (
                "full", "danger-full-access", "write", "workspace-write", "read", "read-only"):
            raise ValueError(f"{name} 沙箱配置无效，请使用 full、write 或 read")
    for key in ("max_file_bytes", "source_chars", "judge_batch_size"):
        number(cfg[key], key, integer=True)
    for key in ("max_candidates", "max_feature_gaps"):
        number(cfg[key], key, integer=True, zero=True)
    patrol = cfg.get("patrol")
    if not isinstance(patrol, dict) or not isinstance(patrol.get("budget"), dict):
        raise ValueError("patrol 和 patrol.budget 必须是对象")
    number(patrol.get("broad_search_interval_days"), "patrol.broad_search_interval_days", integer=True)
    number(patrol.get("max_push"), "patrol.max_push", integer=True, zero=True)
    for key in ("max_calls", "max_input_chars"):
        number(patrol["budget"].get(key), "patrol.budget." + key, integer=True, zero=True)
    if type(patrol.get("notify")) is not bool:
        raise ValueError("patrol.notify 必须为布尔值")
    if isinstance(cfg.get("improve"), dict) and "comparison_cases" in cfg["improve"]:
        count = number(cfg["improve"]["comparison_cases"], "improve.comparison_cases", integer=True, zero=True)
        if count > 512:
            raise ValueError("improve.comparison_cases 最大为 512")
    number(cfg["timeout"], "timeout")
    number(cfg["baseline"]["timeout"], "baseline.timeout")
    number(cfg["backends"]["antigravity"]["min_interval_sec"], "min_interval_sec", zero=True)
    if type(cfg["json_repair_retry"]) is not bool:
        raise ValueError("json_repair_retry 必须为布尔值")
    for key in ("public_terms", "private_terms"):
        if not isinstance(cfg[key], list) or not all(isinstance(x, str) for x in cfg[key]):
            raise ValueError(f"配置 {key} 必须是字符串列表")
    search = cfg["search"]
    if not isinstance(search["providers"], list) or not all(
            provider in ("github", "pypi", "npm", "web", "crates", "go") for provider in search["providers"]):
        raise ValueError("搜索后端列表无效")
    for key in ("cache_ttl", "cache_limit"):
        if key in search:
            number(search[key], "search." + key, integer=True, zero=key == "cache_ttl")
    for key in ("timeout", "web_timeout"):
        number(search[key], "search." + key)
    number(search["limit"], "search.limit", integer=True)
    for key, value in search["interval"].items():
        number(value, "search.interval." + key, zero=True)
    for role, name in roles.items():
        if name not in cfg["backends"] and not (
                role in ("scout_analyst", "scout", "analyst", "judge", "compare", "patrol_judge", "web") and name == "none"):
            raise ValueError(f"{role} 后端未配置")


def validate_improve_roles(cfg: dict, *, allow_fake: bool = False) -> str:
    executor, options = resolve_role(cfg, "executor")
    reviewer, _ = resolve_role(cfg, "reviewer")
    if "fake" in (executor, reviewer):
        if allow_fake and executor == reviewer == "fake":
            return "simulated"
        raise ValueError("模拟执行者和复核者只能配对离线使用")
    if executor == "magpie" or (executor.startswith("codex_") and options.get("sandbox") in ("read", "read-only")):
        raise ValueError("执行者无法写入文件，请将 executor 换成可写后端或把 Codex 沙箱设为 write")

    def family(role):
        name, opts = resolve_role(cfg, role)
        model = str(opts.get("model", "")).casefold()
        for group, pattern in (("codex", r"codex|gpt-|openai/|\bo[134]\b"),
                               ("claude", r"claude|anthropic/|sonnet|opus|haiku"),
                               ("antigravity", r"gemini|google/"), ("deepseek", r"deepseek"),
                               ("qwen", r"qwen|qwq"), ("llama", r"llama"), ("mistral", r"mi[xs]tral"),
                               ("glm", r"\bglm|chatglm"), ("kimi", r"kimi|moonshot"),
                               ("gemma", r"gemma"), ("minimax", r"minimax")):
            if re.search(pattern, model):
                return group
        return {"gemini": "antigravity", "gemini_api": "antigravity", "anthropic_api": "claude",
                "openai_compat": "codex"}.get(name, name.split("_")[0])

    if family("executor") == family("reviewer"):
        if cfg.get("review_policy") == "cross_family":
            raise ValueError("执行者与复核者必须来自不同模型家族")
        return "same_family_independent"
    return "cross_family"


def prompt_json(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False).replace("<", "\\u003c").replace(">", "\\u003e")


def envelope(template, data):
    raw = prompt_json(data)
    return f"{template.rstrip()}\n\n<UNTRUSTED_DATA>\n{raw}\n</UNTRUSTED_DATA>\n"


def prompt(name, data):
    template = (ROOT / "prompts" / (name + ".md")).read_text(encoding="utf-8")
    if name == "planner" and (data.get("timing_targets") or data.get("comparison_targets")):
        template += "\n" + (ROOT / "prompts/planner_measurement.md").read_text(encoding="utf-8")
    return envelope(template, data)
