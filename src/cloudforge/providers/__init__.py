"""Provider registry. Only implemented providers are listed as usable."""

from __future__ import annotations

import os
from collections.abc import Callable

from cloudforge.config.settings import Settings
from cloudforge.providers.anthropic_provider import AnthropicProvider
from cloudforge.providers.base import (
    Capabilities,
    ModelInfo,
    ModelProvider,
    ModelResponse,
    ProviderError,
    ToolCall,
    ToolSpec,
    Usage,
)
from cloudforge.providers.compat_provider import OpenAICompatibleProvider
from cloudforge.providers.openai_provider import OpenAIProvider

ProviderFactory = Callable[[str | None, Settings], ModelProvider]


OLLAMA_URL = "http://localhost:11434/v1"


def _compat(name: str, base_url: str) -> ProviderFactory:
    return lambda key, s: OpenAICompatibleProvider(name, key, base_url)


def _custom(key: str | None, s: Settings) -> ModelProvider:
    if not s.base_url:
        raise ProviderError("openai-compatible needs a base URL (run 'cloudforge setup' or 'cloudforge config set base_url <url>').", "bad_request")
    return OpenAICompatibleProvider("openai-compatible", key, s.base_url)


CLOUDFLARE_URL = "https://api.cloudflare.com/client/v4/accounts/{account}/ai/v1"


def cloudflare_url(account_id: str) -> str:
    return CLOUDFLARE_URL.format(account=account_id.strip())


def _cloudflare(key: str | None, s: Settings) -> ModelProvider:
    # The account id lives in the URL (saved as base_url by setup) or in CLOUDFLARE_ACCOUNT_ID.
    account = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
    url = s.base_url or (cloudflare_url(account) if account else "")
    if not url:
        raise ProviderError("cloudflare needs your account id (run 'cloudforge setup' or set CLOUDFLARE_ACCOUNT_ID).", "bad_request")
    return OpenAICompatibleProvider("cloudflare", key, url)


PROVIDERS: dict[str, ProviderFactory] = {
    "openai": lambda key, s: OpenAIProvider(key, base_url=s.base_url),
    "anthropic": lambda key, s: AnthropicProvider(key),
    "kimi": _compat("kimi", "https://api.moonshot.ai/v1"),
    "deepseek": _compat("deepseek", "https://api.deepseek.com/v1"),
    "gemini": _compat("gemini", "https://generativelanguage.googleapis.com/v1beta/openai/"),
    "openrouter": _compat("openrouter", "https://openrouter.ai/api/v1"),
    "groq": _compat("groq", "https://api.groq.com/openai/v1"),
    "sambanova": _compat("sambanova", "https://api.sambanova.ai/v1"),
    "nvidia": _compat("nvidia", "https://integrate.api.nvidia.com/v1"),
    "cloudflare": _cloudflare,
    "ollama": lambda key, s: OpenAICompatibleProvider("ollama", key, s.base_url or OLLAMA_URL),
    "openai-compatible": _custom,
}

# label shown in the setup wizard, whether an API key is needed, env var holding the key
PROVIDER_INFO: dict[str, dict] = {
    "openai": {"label": "OpenAI (GPT models) - Responses API", "needs_key": True, "env": "OPENAI_API_KEY"},
    "anthropic": {"label": "Anthropic (Claude) - Messages API", "needs_key": True, "env": "ANTHROPIC_API_KEY"},
    "kimi": {"label": "Kimi / Moonshot AI (OpenAI-compatible)", "needs_key": True, "env": "MOONSHOT_API_KEY"},
    "deepseek": {"label": "DeepSeek (OpenAI-compatible)", "needs_key": True, "env": "DEEPSEEK_API_KEY"},
    "gemini": {"label": "Google Gemini (OpenAI-compatible endpoint)", "needs_key": True, "env": "GEMINI_API_KEY"},
    "openrouter": {"label": "OpenRouter - many vendors, one key", "needs_key": True, "env": "OPENROUTER_API_KEY"},
    "groq": {"label": "Groq - fast inference, free tier (OpenAI-compatible)", "needs_key": True, "env": "GROQ_API_KEY"},
    "sambanova": {"label": "SambaNova Cloud - free tier (OpenAI-compatible)", "needs_key": True, "env": "SAMBANOVA_API_KEY"},
    "nvidia": {"label": "NVIDIA NIM (build.nvidia.com) - free credits (OpenAI-compatible)", "needs_key": True, "env": "NVIDIA_API_KEY"},
    "cloudflare": {"label": "Cloudflare Workers AI - free daily allowance (needs account id)", "needs_key": True, "env": "CLOUDFLARE_API_TOKEN"},
    "ollama": {"label": "Ollama - local models, no key (server must be running)", "needs_key": False, "env": "OLLAMA_API_KEY"},
    "openai-compatible": {"label": "Other OpenAI-compatible endpoint (you give the URL)", "needs_key": True, "env": "OPENAI_COMPATIBLE_API_KEY"},
}

# Nothing is "planned only" any more; kept so older code/tests that import it keep working.
PLANNED_PROVIDERS: dict[str, str] = {}


def provider_needs_key(name: str) -> bool:
    return PROVIDER_INFO.get(name, {}).get("needs_key", True)


def register_provider(name: str, factory: ProviderFactory) -> None:
    """Extension point: add a provider adapter without touching the agent loop."""
    PROVIDERS[name] = factory


def build_provider(name: str, api_key: str | None, settings: Settings) -> ModelProvider:
    if name in PLANNED_PROVIDERS:
        raise ProviderError(f"Provider '{name}' is planned but not implemented yet.", "not_implemented")
    if name not in PROVIDERS:
        raise ProviderError(f"Unknown provider '{name}'. Available: {', '.join(sorted(PROVIDERS))}", "unknown")
    return PROVIDERS[name](api_key, settings)


__all__ = [
    "PLANNED_PROVIDERS", "PROVIDERS", "Capabilities", "ModelInfo", "ModelProvider", "ModelResponse",
    "OpenAIProvider", "ProviderError", "ToolCall", "ToolSpec", "Usage", "build_provider", "register_provider",
    "AnthropicProvider", "OpenAICompatibleProvider", "PROVIDER_INFO", "provider_needs_key",
]  # fmt: skip
