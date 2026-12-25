"""Safe errors for the Genie LLM provider. Messages never include credentials."""


class GenieLlmError(Exception):
    """A Genie LLM provider operation failed."""


class GenieLlmConfigError(GenieLlmError):
    """The Gemini provider is missing a usable API key or model."""


class GenieLlmAuthError(GenieLlmError):
    """The Gemini provider rejected the configured credentials."""


class GenieLlmTimeoutError(GenieLlmError):
    """The Gemini request exceeded the overall deadline."""


class GenieLlmRateLimitError(GenieLlmError):
    """The Gemini provider returned a rate-limit response."""


class GenieLlmUnavailableError(GenieLlmError):
    """The Gemini provider failed with a transient server error."""


class GenieLlmRequestError(GenieLlmError):
    """The Gemini provider rejected the request."""


class GenieLlmOutputError(GenieLlmError):
    """The Gemini provider returned an unusable model response."""
