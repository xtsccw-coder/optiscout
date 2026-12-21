"""外发采用技术词白名单。原始查询只在本地留档。"""
import getpass
import ipaddress
import re
import socket
from pathlib import Path
from urllib.parse import urlsplit, unquote

from .vocab import CORE_TECH, GENERIC_CANDIDATE_WORDS, GENERIC_PROJECT_WORDS, TECH
SHA = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", re.I)
SECRET_PARTS = frozenset({"token", "secret", "password", "passwd", "bearer", "api_key", "api-key",
                          "credential", "credentials"})
# Known public package and protocol names. Unknown project identifiers stay local.
PUBLIC_PACKAGES = frozenset("""
ffmpeg webview2 wal egui kv sync.pool sqlite3 hnswlib zig tokio vite vitest serde rayon
pydantic svelte protobuf gradio cmake ziglang uvloop asyncio httpx rustls polars wasm opencv
xgboost pprof sqlite-wal prefetch zstd jemalloc webgpu duckdb huggingface onnxruntime
""".split())
COMPOUND_IDENT = re.compile(r"^[a-z0-9]+(?:[._][a-z0-9]+)+$")
DOTTED_BLOCKED_SUFFIXES = frozenset("""
local internal localhost lan corp home com org net edu gov mil int cn co io dev app ai me uk de fr jp ru
py pyi js jsx ts tsx mjs cjs rs go java cs cpp hpp rb php kt css html sh ps1 vue swift lua sql dart
md toml json yaml yml xml csv txt log env ini cfg conf pem key db sqlite sqlite3 lock bak tmp exe dll so bin
""".split())


SECRET_RULES: list[tuple[str, re.Pattern]] = [
    ("github_token", re.compile(r"(?:gh[pousr]_|github_pat_)[A-Za-z0-9_]{20,}")),
    ("huggingface_token", re.compile(r"\bhf_[A-Za-z0-9_-]{8,}")),
    ("google_oauth", re.compile(r"\bya29\.[A-Za-z0-9._-]{8,}")),
    ("stripe_key", re.compile(r"\b[rs]k_live_[A-Za-z0-9_-]{8,}")),
    ("webhook_url", re.compile(r"https?://(?:hooks\.(?:slack|discord)\.com|(?:discord|discordapp)\.com/api/webhooks)/[^\s]+", re.I)),
    ("openai_key", re.compile(r"sk-(?:proj-|live-|test-)?[A-Za-z0-9_-]{20,}")),
    ("slack_token", re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}")),
    ("google_api_key", re.compile(r"AIza[0-9A-Za-z_-]{20,}")),
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("gitlab_token", re.compile(r"glpat-[A-Za-z0-9_-]{16,}")),
    ("npm_token", re.compile(r"npm_[A-Za-z0-9]{16,}")),
    ("pem_private_key", re.compile(r"-----BEGIN (?:[\w ]*PRIVATE KEY|PGP PRIVATE KEY BLOCK)-----")),
    ("bearer_token", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}")),
    ("basic_auth", re.compile(r"(?i)\bbasic\s+[A-Za-z0-9+/]{8,}={0,2}\b")),
    ("url_credentials", re.compile(r"://[^/\s@]+@")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{10,}\b")),
    ("credential_assignment", re.compile(
        r"(?i)\b(?:[a-z0-9]+_)*(?:api[-_]?key|access[-_]?key|secret[-_]?key|private[-_]?key|"
        r"auth[-_]?token|access[-_]?token|refresh[-_]?token|client[-_]?secret|password|passwd|"
        r"""secret|token|authorization|credential)\b["']?\s*[:=]\s*"""
        r"""(?:"([^"\r\n]*)"|'([^'\r\n]*)'|([a-z0-9_+./~-]+)(?![\w.(+-]))""")),
]


def detect_secret(text) -> str | None:
    value = str(text)
    for kind, pattern in SECRET_RULES:
        for match in pattern.finditer(value):
            if kind == "credential_assignment":
                literal = next(v for v in match.groups() if v is not None).strip()
                if literal.lower() in {"", "none", "true", "false", "null", "undefined", "magpie"}:
                    continue
                if match[3] and (re.fullmatch(r"[a-zA-Z_]\w*(?:\.\w+)+", literal)
                                 or value[match.end():].lstrip().startswith("(")):
                    continue
            return kind
    return None


def sensitive(text):
    return detect_secret(text) is not None


def redact(text):
    masked, private_key = [], False
    for line in str(text).split("\n"):
        if re.search(r"-----BEGIN (?:[\w ]*PRIVATE KEY|PGP PRIVATE KEY BLOCK)-----", line):
            private_key = True
        kind = "pem_private_key" if private_key else detect_secret(line)
        masked.append(f"[疑似密钥:{kind}]" if kind else line)
        if re.search(r"-----END (?:[\w ]*PRIVATE KEY|PGP PRIVATE KEY BLOCK)-----", line):
            private_key = False
    return "\n".join(masked)


def safe_data(value):
    if isinstance(value, dict):
        return {redact(k): safe_data(v) for k, v in value.items()}
    if isinstance(value, list):
        return [safe_data(x) for x in value]
    return redact(value) if isinstance(value, str) else value


HOST_WORDS = set("http https ssh git www github gitlab bitbucket gitee codeberg com org net io dev".split())
PUBLIC_HOSTS = {"github.com", "gitlab.com", "bitbucket.org", "gitee.com", "codeberg.org"}
PACKAGE = re.compile(r"(?:@[a-z0-9][a-z0-9._-]*/)?[a-z0-9][a-z0-9._-]*")


def normalize_remote(remote):
    raw = remote.split("?", 1)[0].split("#", 1)[0].rstrip("/").replace("\\", "/")
    if "://" not in raw:
        raw = re.sub(r"^(?:[^/@:]+@)?([^/:]+):(?=[^/])", r"\1/", raw)
        raw = "//" + raw.lstrip("/")
    try:
        u = urlsplit(raw)
        host = (u.hostname or "").lower()
        path = unquote(u.path).strip("/").removesuffix(".git")
        return "/".join(x for x in (host, path) if x)
    except ValueError:
        return ""


def remote_parts(remote):
    host, _, path = normalize_remote(remote).partition("/")
    parts = path.split("/")
    if host.removeprefix("www.") not in PUBLIC_HOSTS:
        parts.append(host)
    return [p.casefold() for p in parts if p and p.casefold() not in HOST_WORDS]


def valid_url(url):
    if not isinstance(url, str) or re.search(r'[\s\\<>"()\x00-\x1f]', url) or sensitive(url):
        return False
    try:
        u = urlsplit(url)
        host = u.hostname or ""
        if u.scheme not in ("http", "https") or u.username is not None or u.port == 0:
            return False
        try:
            ipaddress.ip_address(host)
            return False
        except ValueError:
            return bool(re.fullmatch(r"(?:[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?\.)+[A-Za-z]{2,}", host)
                        and not host.endswith((".local", ".internal", ".localhost")))
    except ValueError:
        return False


class Sanitizer:
    def __init__(self, root, cfg, remotes=()):
        self.allowed = TECH | PUBLIC_PACKAGES | {x.casefold() for x in cfg.get("public_terms", [])}
        self.explicit_private = {x.casefold() for x in cfg.get("private_terms", []) if x}
        self.inferred_exact = {str(root).replace("\\", "/").rstrip("/").split("/")[-1].casefold(),
                               getpass.getuser().casefold(), socket.gethostname().casefold()}
        for remote in remotes:
            self.inferred_exact.update(remote_parts(remote))

        def parts(words):
            return {part for term in words for part in [term, *re.findall("[a-z0-9]+", term)]
                    if len(part) >= 2 and part not in CORE_TECH and part not in PUBLIC_PACKAGES and part not in HOST_WORDS}
        self.inferred_substr = parts(self.inferred_exact)
        self.explicit_private.update(parts(self.explicit_private))
        self.private_pieces = self.explicit_private | (self.inferred_exact - CORE_TECH)
        self.substrings = {p for p in self.explicit_private | self.inferred_substr if len(p) >= 4}

    def _is_private(self, part):
        if (part in self.explicit_private or part in self.inferred_exact
                or any(p in part for p in self.substrings)):
            return True
        pieces = [p for p in re.split(r"[._-]+", part) if p]
        return len(pieces) > 1 and any(p in self.private_pieces for p in pieces)

    def _is_public_token(self, part):
        if part in self.allowed:
            return True
        if not COMPOUND_IDENT.fullmatch(part) or not re.search(r"[a-z]", part):
            return False
        if "." in part:
            dot_parts = part.split(".")
            if dot_parts[-1] in DOTTED_BLOCKED_SUFFIXES:
                return False
        else:
            dot_parts = [part]
        for seg in dot_parts:
            if seg in SECRET_PARTS:
                return False
            if seg in self.allowed:
                continue
            if "_" not in seg:
                return False
            sub_parts = seg.split("_")
            if any(len(sub) < 2 or sub in SECRET_PARTS or sub not in self.allowed for sub in sub_parts):
                return False
        return True

    def assess_quality(self, raw, cleaned, *, scope="candidate"):
        raw_tokens = raw.casefold().split()
        kept_tokens = cleaned.casefold().split()
        if not kept_tokens:
            return []
        issues = []
        if len(raw_tokens) >= 2 and (len(raw_tokens) - len(kept_tokens)) * 2 >= len(raw_tokens):
            issues.append("净化后信息不足")
        generic = GENERIC_PROJECT_WORDS if scope == "project" else GENERIC_CANDIDATE_WORDS
        if all(tok in generic for tok in kept_tokens):
            if "净化后信息不足" not in issues:
                issues.append("净化后信息不足")
            if scope == "project":
                issues.append("项目查询过于泛化")
        return issues

    def clean(self, raw):
        kept, reasons = [], []
        if sensitive(raw) or re.search(
                r"(?i)(?:^|\s)(?:bearer|token|secret|password|passwd|credential|api[-_]?key)(?:\s|$)", raw):
            return "", ["疑似密钥，整条拒绝"]
        if re.search(r"[\x00-\x1f\x7f]", raw):
            return "", ["含控制字符"]
        for part in raw.casefold().split():
            if (len(part) > 214 or ".." in part or not PACKAGE.fullmatch(part)
                    or re.fullmatch(r"(?:\d+\.){3}\d+", part)):
                reasons.append("路径、地址或格式不符")
            elif self._is_private(part):
                reasons.append("私有名称")
            elif not self._is_public_token(part):
                reasons.append("非公开技术词")
            elif len(kept) < 12:
                kept.append(part)
            else:
                reasons.append("超过词数限制")
        return " ".join(kept), sorted(set(reasons))
