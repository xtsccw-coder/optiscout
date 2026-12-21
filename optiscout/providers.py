"""Stateless model transports. No tools, automatic redirects or secrets in URLs."""
from __future__ import annotations

import json
import http.client
import os
import re
import subprocess
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote, urlsplit

from .winutil import CREATE_NO_WINDOW

LOCAL = {"127.0.0.1", "localhost", "::1"}
LIMIT = 8 * 1024 * 1024
ADAPTERS = {}


class ProviderError(RuntimeError):
    def __init__(self, category, message):
        self.category = category
        super().__init__(message)


def endpoint(url):
    u = urlsplit(url)
    if (not u.hostname or u.username is not None or u.query or u.fragment or
            any(ch.isspace() or ch == "\\" for ch in url) or
            (u.scheme != "https" and not (u.scheme == "http" and u.hostname in LOCAL))):
        raise ValueError("服务地址须为 HTTPS 或本机 HTTP，不能包含凭据或查询参数")
    if u.port == 0:
        raise ValueError("服务端口无效")
    return url.rstrip("/")


def private_write(path, data):
    """Restrict access before writing. A failed replacement never truncates a key."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            if os.name == "nt":
                system = Path(os.environ["SystemRoot"]) / "System32"
                sid = subprocess.check_output([system / "whoami.exe", "/user", "/fo", "csv", "/nh"],
                                              creationflags=CREATE_NO_WINDOW, timeout=10)
                user = re.search(rb"S-1-[0-9-]+", sid)
                if not user:
                    raise OSError("无法识别当前用户")
                subprocess.run([system / "icacls.exe", tmp, "/inheritance:r", "/grant:r",
                                "*" + user[0].decode() + ":F"], check=True, capture_output=True,
                               creationflags=CREATE_NO_WINDOW, timeout=10)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def credential_path(name, base):
    import hashlib
    code = hashlib.sha256((name + "\n" + endpoint(base)).encode()).hexdigest()
    return Path.home() / ".optiscout" / "credentials" / (code + ".key")


def key_for(name, cfg):
    adapter = ADAPTERS[name]
    url = endpoint(cfg.get("base_url") or adapter.base)
    if cfg.get("api_key"):
        return cfg["api_key"]
    path = credential_path(name, url)
    if path.is_file() and not path.is_symlink():
        return path.read_text("utf8").strip()
    # Never forward the vendor's default environment key to an alternative host.
    var = cfg.get("api_key_env") or (adapter.env if url == adapter.base else "")
    if var and not re.fullmatch(r"[A-Z][A-Z0-9_]{1,90}", var):
        raise ValueError("密钥环境变量名无效")
    return os.environ.get(var, "") if var else ""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class BackendAdapter:
    def __init_subclass__(cls, **kw):
        super().__init_subclass__(**kw)
        ADAPTERS[cls.name] = cls

    def __init__(self, cfg):
        self.url = endpoint(cfg.get("base_url") or self.base)
        self.model = cfg.get("model", "")
        if not isinstance(self.model, str) or not self.model.strip() or len(self.model) > 160:
            raise ValueError("请填写模型名称")
        self.stream = cfg.get("stream", False)
        self.limit = cfg.get("max_output_tokens", 4096)
        if type(self.stream) is not bool or type(self.limit) is not int or self.limit < 1:
            raise ValueError("流式开关或输出上限无效")
        self.key = key_for(self.name, cfg)
        if not self.key and urlsplit(self.url).hostname not in LOCAL:
            raise ProviderError("auth", "尚未配置 API 密钥，请先保存密钥或设置对应环境变量")
        if not isinstance(self.key, str) or not self.key.isascii() or any(c.isspace() for c in self.key):
            raise ValueError("密钥格式无效")

    def invoke(self, prompt, timeout):
        path, body, headers = self.request(prompt)
        req = urllib.request.Request(self.url + path, json.dumps(body).encode(), {
            "Content-Type": "application/json", "Accept": "text/event-stream" if self.stream else "application/json",
            **headers})
        handlers = [NoRedirect()]
        if urlsplit(self.url).hostname in LOCAL:
            handlers.append(urllib.request.ProxyHandler({}))
        try:
            with urllib.request.build_opener(*handlers).open(req, timeout=timeout) as response:
                raw = response.read(LIMIT + 1)
            if len(raw) > LIMIT:
                raise ProviderError("format", "服务响应超过 8 MiB，请减小输出上限")
            if self.stream:
                chunks, finished = [], False
                for frame in raw.decode("utf8").replace("\r\n", "\n").split("\n\n"):
                    data = "\n".join(line[5:].lstrip() for line in frame.splitlines() if line.startswith("data:"))
                    if not data:
                        continue
                    if data == "[DONE]":
                        finished = True
                        break
                    obj = json.loads(data)
                    if obj.get("error"):
                        raise ProviderError("network", "流式请求中断，请稍后重试")
                    text, done = self.extract(obj)
                    chunks.append(text)
                    finished |= done
                if not finished:
                    raise ProviderError("format", "流式响应未正常结束，未采用部分答案")
                result = "".join(chunks)
            else:
                result = self.extract(json.loads(raw))[0]
            if not isinstance(result, str) or not result:
                raise ValueError
            return result.replace(self.key, "[已隐藏]") if self.key else result
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise ProviderError("auth", "鉴权失败，请检查密钥和模型权限") from None
            if exc.code in (402, 429):
                raise ProviderError("quota", "额度不足或请求过快，请检查余额或稍后重试") from None
            raise ProviderError("http", f"模型服务返回 HTTP {exc.code}，请检查地址和模型名") from None
        except (OSError, TimeoutError, http.client.HTTPException):
            raise ProviderError("network", "连接模型失败，请检查网络、服务地址和超时设置") from None
        except (ValueError, KeyError, IndexError, AttributeError, TypeError, RecursionError):
            raise ProviderError("format", "模型响应格式不符合所选协议，请检查服务类型") from None


class OpenAICompatible(BackendAdapter):
    name, base, env = "openai_compat", "https://api.openai.com/v1", "OPENAI_API_KEY"

    def request(self, prompt):
        return "/chat/completions", dict(model=self.model, messages=[dict(role="user", content=prompt)],
                                         stream=self.stream, max_tokens=self.limit), (
            {"Authorization": "Bearer " + self.key} if self.key else {})

    def extract(self, obj):
        if self.stream and not obj.get("choices"):
            return "", False
        choice = obj["choices"][0]
        if choice.get("finish_reason") in ("length", "content_filter"):
            raise ValueError
        return choice["delta" if self.stream else "message"].get("content") or "", bool(choice.get("finish_reason"))


class Anthropic(BackendAdapter):
    name, base, env = "anthropic_api", "https://api.anthropic.com/v1", "ANTHROPIC_API_KEY"

    def request(self, prompt):
        return "/messages", dict(model=self.model, messages=[dict(role="user", content=prompt)],
                                 stream=self.stream, max_tokens=self.limit), {
            "x-api-key": self.key, "anthropic-version": "2023-06-01"}

    def extract(self, obj):
        if self.stream:
            delta = obj.get("delta", {})
            if delta.get("stop_reason") == "max_tokens":
                raise ValueError
            return delta.get("text", "") if delta.get("type") == "text_delta" else "", obj["type"] == "message_stop"
        if obj.get("stop_reason") == "max_tokens":
            raise ValueError
        return "".join(item["text"] for item in obj["content"] if item.get("type") == "text"), True


class Gemini(BackendAdapter):
    name, base, env = "gemini_api", "https://generativelanguage.googleapis.com/v1beta", "GEMINI_API_KEY"

    def request(self, prompt):
        method = "streamGenerateContent?alt=sse" if self.stream else "generateContent"
        return "/models/" + quote(self.model.removeprefix("models/"), safe="") + ":" + method, {
            "contents": [{"parts": [{"text": prompt}]}], "generationConfig": {"maxOutputTokens": self.limit}
        }, {"x-goog-api-key": self.key}

    def extract(self, obj):
        item = obj["candidates"][0]
        if item.get("finishReason") not in (None, "STOP"):
            raise ValueError
        return "".join(p.get("text", "") for p in item["content"]["parts"] if not p.get("thought")), (
            item.get("finishReason") == "STOP")
