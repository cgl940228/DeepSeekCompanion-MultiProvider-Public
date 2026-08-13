from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ProviderTemplate:
    provider_id: str
    label: str
    api_style: str
    base_url: str
    default_model: str
    models: tuple[tuple[str, str], ...]
    description: str
    supports_image_input: bool


PROVIDERS: tuple[ProviderTemplate, ...] = (
    ProviderTemplate(
        provider_id="deepseek",
        label="DeepSeek",
        api_style="openai",
        base_url="https://api.deepseek.com",
        default_model="deepseek-v4-flash",
        models=(
            ("V4 Flash · 日常陪伴／省用量", "deepseek-v4-flash"),
            ("V4 Pro · 复杂分析／办公", "deepseek-v4-pro"),
        ),
        description="目前正式版使用的平台；适合中文日常陪伴与低成本办公。",
        supports_image_input=False,
    ),
    ProviderTemplate(
        provider_id="openai",
        label="OpenAI GPT",
        api_style="openai",
        base_url="https://api.openai.com/v1",
        default_model="gpt-5.6-luna",
        models=(
            ("GPT-5.6 Luna · 低成本日常／视觉", "gpt-5.6-luna"),
            ("GPT-5.6 Terra · 均衡办公／视觉", "gpt-5.6-terra"),
            ("GPT-5.6 Sol · 高难度推理", "gpt-5.6-sol"),
        ),
        description=(
            "支持 GPT 文字与视觉模型；API 费用与 ChatGPT 订阅分开计算。"
            "可直接读取确认后的图片与截图；原图只用于单次请求，不存入聊天资料库。"
        ),
        supports_image_input=True,
    ),
    ProviderTemplate(
        provider_id="gemini",
        label="Google Gemini",
        api_style="openai",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        default_model="gemini-3.6-flash",
        models=(
            ("Gemini 3.6 Flash · 稳定均衡多模态", "gemini-3.6-flash"),
            ("Gemini 3.5 Flash-Lite · 低成本多模态", "gemini-3.5-flash-lite"),
            ("Gemini 3.1 Pro · 复杂任务（预览）", "gemini-3.1-pro-preview"),
            ("Gemini 2.5 Flash · 稳定快速", "gemini-2.5-flash"),
            ("Gemini 2.5 Pro · 复杂任务", "gemini-2.5-pro"),
        ),
        description=(
            "通过 Google 官方 OpenAI 相容端点连接，可直接读取确认后的图片与截图；"
            "原图只用于单次请求，不存入聊天资料库。"
        ),
        supports_image_input=True,
    ),
    ProviderTemplate(
        provider_id="anthropic",
        label="Anthropic Claude",
        api_style="anthropic",
        base_url="https://api.anthropic.com/v1",
        default_model="claude-haiku-4-5",
        models=(
            ("Claude Haiku 4.5 · 快速日常", "claude-haiku-4-5"),
            ("Claude Sonnet 4.6 · 写作／长文件", "claude-sonnet-4-6"),
            ("Claude Opus 4.7 · 复杂办公", "claude-opus-4-7"),
        ),
        description="使用 Claude 原生 Messages API，支持文字、长文件及确认后的图片与截图。",
        supports_image_input=True,
    ),
    ProviderTemplate(
        provider_id="openrouter",
        label="OpenRouter",
        api_style="openai",
        base_url="https://openrouter.ai/api/v1",
        default_model="openrouter/auto",
        models=(
            ("OpenRouter Auto · 自动选择", "openrouter/auto"),
        ),
        description="单一 API 可连接许多厂商；模型名称可直接输入，资料会经过 OpenRouter 路由。",
        supports_image_input=True,
    ),
    ProviderTemplate(
        provider_id="custom",
        label="自订相容 API",
        api_style="openai",
        base_url="https://",
        default_model="custom-model",
        models=(),
        description="用于其他 OpenAI Chat Completions 相容服务；请自行填写 Base URL 与模型 ID。",
        supports_image_input=True,
    ),
)

PROVIDER_BY_ID = {provider.provider_id: provider for provider in PROVIDERS}
PROVIDER_CHOICES = tuple((provider.label, provider.provider_id) for provider in PROVIDERS)


def provider_template(provider_id: str) -> ProviderTemplate:
    return PROVIDER_BY_ID.get(provider_id, PROVIDER_BY_ID["deepseek"])


def provider_models(provider_id: str) -> tuple[tuple[str, str], ...]:
    return provider_template(provider_id).models


def provider_supports_image_input(provider_id: str) -> bool:
    return provider_template(provider_id).supports_image_input


def default_profiles() -> dict[str, dict[str, str]]:
    return {
        provider.provider_id: {
            "base_url": provider.base_url,
            "model": provider.default_model,
        }
        for provider in PROVIDERS
    }


def profile_value(settings: object, provider_id: str, field: str) -> str:
    template = provider_template(provider_id)
    fallback = template.base_url if field == "base_url" else template.default_model
    getter = getattr(settings, "get")
    return str(getter(f"api.profiles.{provider_id}.{field}", fallback) or fallback).strip()
