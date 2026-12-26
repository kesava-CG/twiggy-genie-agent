"""Select the configured Genie LLM provider without exposing credentials."""

from __future__ import annotations

from backend.app.config import Settings, get_settings, usable_gemini_api_key, usable_sarvam_api_key
from backend.app.genie.llm import GeminiProvider, LlmProvider
from backend.app.genie.llm_errors import GenieLlmConfigError
from backend.app.genie.sarvam import SarvamProvider


def build_llm_provider(settings: Settings | None = None) -> LlmProvider | None:
    """Return the selected provider, or None when that provider is not configured."""
    current = settings or get_settings()
    if current.genie_llm_provider == "sarvam":
        if usable_sarvam_api_key(current.sarvam_api_key) is None:
            return None
        try:
            return SarvamProvider.from_settings()
        except GenieLlmConfigError:
            return None
    if usable_gemini_api_key(current.gemini_api_key) is None:
        return None
    try:
        return GeminiProvider.from_settings()
    except GenieLlmConfigError:
        return None
