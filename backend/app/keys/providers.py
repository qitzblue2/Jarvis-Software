"""Catalog of optional external services and how to verify a key.

Every service here is OPTIONAL. JARVIS works fully offline without any of them.
Cloud AI providers additionally stay unused until JARVIS_CLOUD_ENABLED=true.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

import httpx

Category = Literal["cloud_ai", "data", "smart_home", "downloads"]


@dataclass(frozen=True)
class Provider:
    id: str
    name: str
    env: str
    category: Category
    used_for: str
    get_key_url: str
    test_url: str
    auth: Literal["bearer", "x-api-key", "goog", "query", "none"] = "bearer"
    extra_headers: dict[str, str] = field(default_factory=dict)
    key_hint: str = ""
    key_pattern: str = r".{8,}"
    url_env: str | None = None  # providers that also need a base URL (e.g. Home Assistant)
    privacy: str = "Requests are sent to this company's servers."


PROVIDERS: list[Provider] = [
    Provider("openai", "OpenAI", "OPENAI_API_KEY", "cloud_ai",
             "optional cloud chat model", "https://platform.openai.com/api-keys",
             "https://api.openai.com/v1/models", key_hint="starts with sk-", key_pattern=r"sk-[\w\-]{20,}"),
    Provider("anthropic", "Anthropic (Claude)", "ANTHROPIC_API_KEY", "cloud_ai",
             "optional cloud chat model", "https://console.anthropic.com/settings/keys",
             "https://api.anthropic.com/v1/models", auth="x-api-key",
             extra_headers={"anthropic-version": "2023-06-01"},
             key_hint="starts with sk-ant-", key_pattern=r"sk-ant-[\w\-]{20,}"),
    Provider("gemini", "Google Gemini", "GEMINI_API_KEY", "cloud_ai",
             "optional cloud chat model", "https://aistudio.google.com/app/apikey",
             "https://generativelanguage.googleapis.com/v1beta/models", auth="goog",
             key_hint="starts with AIza", key_pattern=r"AIza[\w\-]{30,}"),
    Provider("groq", "Groq", "GROQ_API_KEY", "cloud_ai",
             "optional fast cloud inference", "https://console.groq.com/keys",
             "https://api.groq.com/openai/v1/models", key_hint="starts with gsk_", key_pattern=r"gsk_\w{20,}"),
    Provider("openrouter", "OpenRouter", "OPENROUTER_API_KEY", "cloud_ai",
             "optional access to many cloud models", "https://openrouter.ai/settings/keys",
             "https://openrouter.ai/api/v1/key", key_hint="starts with sk-or-", key_pattern=r"sk-or-[\w\-]{20,}"),
    Provider("mistral", "Mistral AI", "MISTRAL_API_KEY", "cloud_ai",
             "optional cloud chat model", "https://console.mistral.ai/api-keys",
             "https://api.mistral.ai/v1/models", key_pattern=r"\w{24,}"),
    Provider("openweathermap", "OpenWeatherMap", "OPENWEATHER_API_KEY", "data",
             "weather answers (\"what's the weather?\")", "https://home.openweathermap.org/api_keys",
             "https://api.openweathermap.org/data/2.5/weather?q=London", auth="query",
             key_hint="32 hex characters", key_pattern=r"[0-9a-f]{32}",
             privacy="Only the city you ask about is sent."),
    Provider("huggingface", "Hugging Face", "HF_TOKEN", "downloads",
             "downloading gated open models (most need no token)", "https://huggingface.co/settings/tokens",
             "https://huggingface.co/api/whoami-v2", key_hint="starts with hf_", key_pattern=r"hf_\w{20,}",
             privacy="Only used when downloading models."),
    Provider("home_assistant", "Home Assistant (local)", "HOME_ASSISTANT_TOKEN", "smart_home",
             "controlling devices you already have in Home Assistant",
             "Home Assistant → your profile → Security → Long-lived access tokens",
             "{url}/api/", url_env="HOME_ASSISTANT_URL", key_pattern=r"[\w\-.]{40,}",
             privacy="Stays on your local network."),
]

BY_ID = {p.id: p for p in PROVIDERS}


def looks_valid(p: Provider, key: str) -> bool:
    return re.fullmatch(p.key_pattern, key) is not None


@dataclass
class TestResult:
    ok: bool
    message: str


def test_key(p: Provider, key: str, base_url: str | None = None, timeout: float = 10.0) -> TestResult:
    """Make one harmless read-only request. The key is only placed in a header/query, never logged."""
    url = p.test_url
    if "{url}" in url:
        if not base_url:
            return TestResult(False, f"{p.url_env} is not set")
        url = url.replace("{url}", base_url.rstrip("/"))
    headers = dict(p.extra_headers)
    params: dict[str, str] = {}
    if p.auth == "bearer":
        headers["Authorization"] = f"Bearer {key}"
    elif p.auth == "x-api-key":
        headers["x-api-key"] = key
    elif p.auth == "goog":
        headers["x-goog-api-key"] = key
    elif p.auth == "query":
        params["appid"] = key
    try:
        r = httpx.get(url, headers=headers, params=params, timeout=timeout, follow_redirects=False)
    except httpx.TimeoutException:
        return TestResult(False, "timed out - check your internet connection")
    except httpx.HTTPError as exc:
        return TestResult(False, f"could not connect ({type(exc).__name__})")
    if r.status_code == 200:
        return TestResult(True, "key accepted")
    if r.status_code in (401, 403):
        return TestResult(False, "key rejected by the service (wrong, expired or no permission)")
    if r.status_code == 429:
        return TestResult(True, "key accepted but rate-limited right now")
    return TestResult(False, f"unexpected response (HTTP {r.status_code})")
