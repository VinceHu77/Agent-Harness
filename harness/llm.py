"""OpenAI-compatible LLM client（标准库实现，无第三方依赖）。

支持 DeepSeek / OpenAI / vLLM / Ollama 等兼容 ``/chat/completions`` 的服务。
API Key 只从环境变量或项目根目录的 ``.env`` 读取，不写入代码、日志或 trace。
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

__all__ = [
    "ChatClient",
    "Completion",
    "LLMConfig",
    "LLMError",
    "ToolCall",
    "load_env_file",
]

API_KEY_ENVS = ("LLM_API_KEY", "DEEPSEEK_API_KEY", "OPENAI_API_KEY")
DEFAULT_DEEPSEEK_BASE = "https://api.deepseek.com"
DEFAULT_OPENAI_BASE = "https://api.openai.com/v1"
DEFAULT_TIMEOUT = 120.0
DEFAULT_RETRIES = 2
DEFAULT_TEMPERATURE = 0.0
DEFAULT_MAX_TOKENS = 4096


class LLMError(RuntimeError):
    """模型服务不可用，或返回了无法解析的响应。"""


@dataclass
class ToolCall:
    """一次工具调用请求。arguments 保持原始 JSON 字符串。"""

    id: str
    name: str
    arguments: str


@dataclass
class Completion:
    """把不同服务的响应收敛成统一结构。"""

    content: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    finish_reason: str = ""
    usage: dict = field(default_factory=dict)

    def to_message(self) -> dict:
        """转回 OpenAI 格式的 assistant 消息，供多步 loop 回传。"""
        msg: dict = {"role": "assistant", "content": self.content or ""}
        if self.tool_calls:
            msg["tool_calls"] = [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {
                        "name": call.name,
                        "arguments": call.arguments,
                    },
                }
                for call in self.tool_calls
            ]
        return msg


def load_env_file(path: str | Path | None = None, *, override: bool = False) -> None:
    """加载简单的 KEY=VALUE 文件；默认不覆盖已有环境变量。"""
    if path is None:
        path = Path(__file__).resolve().parents[1] / ".env"
    p = Path(path).expanduser()
    if not p.exists():
        return
    for raw in p.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if not key:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if override:
            os.environ[key] = value
        else:
            os.environ.setdefault(key, value)


def _first_env(*names: str) -> str:
    for name in names:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return ""


@dataclass
class LLMConfig:
    """模型连接配置。"""

    api_key: str
    base_url: str
    model: str
    timeout: float = DEFAULT_TIMEOUT
    retries: int = DEFAULT_RETRIES
    temperature: float = DEFAULT_TEMPERATURE
    max_tokens: int = DEFAULT_MAX_TOKENS

    @classmethod
    def from_env(
        cls,
        env_file: str | Path | None = None,
        *,
        base_url: str | None = None,
        model: str | None = None,
        api_key: str | None = None,
    ) -> "LLMConfig":
        load_env_file(env_file)
        key = (api_key or _first_env(*API_KEY_ENVS)).strip()
        has_deepseek = bool(_first_env("DEEPSEEK_API_KEY"))
        resolved_base = (
            base_url
            or _first_env("LLM_BASE_URL", "DEEPSEEK_BASE_URL", "OPENAI_BASE_URL")
            or (DEFAULT_DEEPSEEK_BASE if has_deepseek else DEFAULT_OPENAI_BASE)
        ).rstrip("/")
        resolved_model = (
            model
            or _first_env("LLM_MODEL", "DEEPSEEK_MODEL", "OPENAI_MODEL")
            or ("deepseek-chat" if "deepseek" in resolved_base.lower() else "gpt-4o-mini")
        )
        timeout = float(_first_env("LLM_TIMEOUT") or DEFAULT_TIMEOUT)
        max_tokens = int(_first_env("LLM_MAX_TOKENS") or DEFAULT_MAX_TOKENS)
        retries = int(_first_env("LLM_RETRIES") or DEFAULT_RETRIES)
        return cls(api_key=key, base_url=resolved_base, model=resolved_model,
                   timeout=timeout, max_tokens=max_tokens, retries=retries)

    @property
    def endpoint(self) -> str:
        base = self.base_url.rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        return base + "/chat/completions"

    def masked_key(self) -> str:
        if not self.api_key:
            return "<unset>"
        if len(self.api_key) <= 8:
            return "<set>"
        return self.api_key[:3] + "..." + self.api_key[-4:]


class ChatClient:
    """同步、非流式 chat client；只有网络类临时错误会重试。"""

    def __init__(self, config: LLMConfig | None = None, **overrides):
        self.config = config or LLMConfig.from_env()
        for key, value in overrides.items():
            if value is not None and hasattr(self.config, key):
                setattr(self.config, key, value)
        self.is_deepseek = "deepseek" in self.config.base_url.lower()

    def chat(
        self,
        messages: list[dict],
        tools: list[dict] | None = None,
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> Completion:
        payload: dict = {
            "model": self.config.model,
            "messages": messages,
            "temperature": self.config.temperature if temperature is None else temperature,
            "max_tokens": self.config.max_tokens if max_tokens is None else max_tokens,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        # DeepSeek 默认开启 thinking；带 tools 时需要回传 reasoning_content，
        # 本客户端不保存它，因此显式关闭。
        if self.is_deepseek:
            payload["thinking"] = {"type": "disabled"}

        return self._parse(self._post_with_retry(payload))

    def _post_with_retry(self, payload: dict) -> dict:
        last: Exception | None = None
        for attempt in range(self.config.retries + 1):
            try:
                return self._post(payload)
            except urllib.error.HTTPError as exc:
                # 4xx（除 429）重试没有意义
                if 400 <= exc.code < 500 and exc.code != 429:
                    detail = exc.read().decode(errors="replace")[:800]
                    raise LLMError(f"HTTP {exc.code}: {detail}") from exc
                last = exc
            except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
                last = exc
            if attempt < self.config.retries:
                time.sleep(1.5 * (attempt + 1))
        raise LLMError(f"无法连接模型服务 {self.config.endpoint}: {last}")

    def _post(self, payload: dict) -> dict:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"
        req = urllib.request.Request(self.config.endpoint, data=body, headers=headers)
        with urllib.request.urlopen(req, timeout=self.config.timeout) as resp:
            raw = resp.read()
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise LLMError(f"响应不是合法 JSON: {exc}") from exc

    @staticmethod
    def _parse(data: dict) -> Completion:
        try:
            choice = data["choices"][0]
            msg = choice["message"]
        except (KeyError, IndexError) as exc:
            raise LLMError(f"响应格式异常: {str(data)[:500]}") from exc

        calls: list[ToolCall] = []
        for i, raw in enumerate(msg.get("tool_calls") or []):
            fn = raw.get("function") or {}
            args = fn.get("arguments")
            if not isinstance(args, str):
                args = json.dumps(args or {}, ensure_ascii=False)
            calls.append(
                ToolCall(
                    id=raw.get("id") or f"call_{i}",
                    name=fn.get("name") or "",
                    arguments=args,
                )
            )
        return Completion(
            content=(msg.get("content") or "").strip(),
            tool_calls=calls,
            finish_reason=choice.get("finish_reason") or "",
            usage=data.get("usage") or {},
        )
