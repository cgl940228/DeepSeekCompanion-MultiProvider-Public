from __future__ import annotations

import base64
import re
import time
from dataclasses import dataclass
from typing import Any

import httpx

from app.api.provider_catalog import provider_template


@dataclass(slots=True)
class APIConfig:
    api_key: str
    provider_id: str = "deepseek"
    base_url: str = "https://api.deepseek.com"
    model: str = "deepseek-v4-flash"
    temperature: float = 0.8
    max_tokens: int = 1000
    timeout: float = 45


class ProviderError(RuntimeError):
    pass


def image_message_content(text: str, media_type: str, image_data: bytes) -> list[dict[str, Any]]:
    encoded = base64.b64encode(image_data).decode("ascii")
    return [
        {"type": "text", "text": text},
        {
            "type": "image_url",
            "image_url": {"url": f"data:{media_type};base64,{encoded}"},
        },
    ]


def openai_chat_payload(config: APIConfig, messages: list[dict[str, Any]]) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": config.model,
        "messages": messages,
        "temperature": config.temperature,
        "stream": False,
    }
    if config.provider_id == "openai":
        payload["max_completion_tokens"] = config.max_tokens
        if config.model.casefold().startswith("gpt-5."):
            # Current GPT-5 family reasoning models do not consistently accept
            # sampling controls across modes; use their provider defaults.
            payload.pop("temperature", None)
    else:
        payload["max_tokens"] = config.max_tokens
    if config.provider_id == "deepseek" and config.model.casefold().startswith("deepseek-v4-"):
        payload["thinking"] = {"type": "disabled"}
    return payload


_DATA_IMAGE_URL = re.compile(r"^data:([^;,]+);base64,(.+)$", re.DOTALL)


def _anthropic_content(content: Any) -> Any:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return str(content)
    blocks: list[dict[str, Any]] = []
    for part in content:
        if not isinstance(part, dict):
            continue
        if part.get("type") == "text":
            blocks.append({"type": "text", "text": str(part.get("text", ""))})
            continue
        if part.get("type") != "image_url":
            continue
        image_url = part.get("image_url", {})
        url = image_url.get("url", "") if isinstance(image_url, dict) else ""
        match = _DATA_IMAGE_URL.match(str(url))
        if not match:
            raise ValueError("Claude 图片输入目前只接受本机 Base64 图片。")
        blocks.append(
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": match.group(1),
                    "data": match.group(2),
                },
            }
        )
    return blocks


def anthropic_payload(config: APIConfig, messages: list[dict[str, Any]]) -> dict[str, Any]:
    system_parts = [
        str(message["content"])
        for message in messages
        if message.get("role") == "system" and isinstance(message.get("content"), str)
    ]
    conversation = [
        {"role": message["role"], "content": _anthropic_content(message["content"])}
        for message in messages
        if message.get("role") in {"user", "assistant"}
    ]
    payload: dict[str, Any] = {
        "model": config.model,
        "messages": conversation,
        "max_tokens": config.max_tokens,
        "temperature": config.temperature,
    }
    if system_parts:
        payload["system"] = "\n\n".join(system_parts)
    return payload


def friendly_error(exc: Exception, provider_id: str) -> str:
    label = provider_template(provider_id).label
    if isinstance(exc, httpx.TimeoutException):
        return f"{label} 请求逾时，请稍后重试或调高逾时秒数。"
    if isinstance(exc, httpx.ConnectError):
        return f"无法连接到 {label}，请检查网路与 API Base URL。"
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        if status == 401:
            return f"{label} API Key 无效或尚未授权。"
        if status == 402:
            return f"{label} 帐户额度不足。"
        if status == 404:
            return f"{label} API 位址或模型名称不正确。"
        if status == 429:
            return f"{label} 请求过于频繁或已达到额度限制。"
        if status >= 500:
            return f"{label} 服务暂时异常，请稍后重试。"
        return f"{label} API 回传错误（HTTP {status}）。"
    return f"呼叫 {label} 时发生错误：{exc}"


class ProviderClient:
    """Multi-provider text client with OpenAI-compatible and Anthropic adapters."""

    def __init__(self, config: APIConfig) -> None:
        self.config = config

    def _request_parts(self, messages: list[dict[str, Any]]) -> tuple[str, dict[str, str], dict[str, Any]]:
        template = provider_template(self.config.provider_id)
        base_url = self.config.base_url.rstrip("/")
        if template.api_style == "anthropic":
            return (
                f"{base_url}/messages",
                {
                    "x-api-key": self.config.api_key,
                    "anthropic-version": "2023-06-01",
                    "Content-Type": "application/json",
                },
                anthropic_payload(self.config, messages),
            )
        headers = {
            "Authorization": f"Bearer {self.config.api_key}",
            "Content-Type": "application/json",
        }
        if self.config.provider_id == "openrouter":
            headers["X-Title"] = "DeepSeek Companion MultiProvider"
        return f"{base_url}/chat/completions", headers, openai_chat_payload(self.config, messages)

    def _extract_content(self, data: dict[str, Any]) -> str:
        if provider_template(self.config.provider_id).api_style == "anthropic":
            blocks = data.get("content", [])
            text = "\n".join(
                str(block.get("text", ""))
                for block in blocks
                if isinstance(block, dict) and block.get("type") == "text"
            )
            return text.strip()
        content = data["choices"][0]["message"]["content"]
        return content.strip() if isinstance(content, str) else ""

    def chat(self, messages: list[dict[str, Any]], *, retries: int = 2) -> str:
        template = provider_template(self.config.provider_id)
        if not self.config.api_key:
            raise ProviderError(f"尚未设定 {template.label} API Key，请前往「设定 → API」储存。")
        endpoint, headers, payload = self._request_parts(messages)
        last_error: Exception | None = None
        for attempt in range(retries + 1):
            try:
                with httpx.Client(timeout=self.config.timeout) as client:
                    response = client.post(endpoint, headers=headers, json=payload)
                    response.raise_for_status()
                    data = response.json()
                content = self._extract_content(data)
                if not content:
                    raise ValueError("回传内容为空")
                return content
            except (httpx.RequestError, httpx.HTTPStatusError, KeyError, TypeError, ValueError) as exc:
                last_error = exc
                retryable = not isinstance(exc, httpx.HTTPStatusError) or exc.response.status_code in {
                    429,
                    500,
                    502,
                    503,
                    504,
                }
                if attempt >= retries or not retryable:
                    break
                time.sleep(0.75 * (2**attempt))
        raise ProviderError(friendly_error(last_error or RuntimeError("未知错误"), self.config.provider_id)) from last_error
