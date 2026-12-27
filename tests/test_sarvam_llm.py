import asyncio
import logging
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest
from sarvamai.core.api_error import ApiError

from backend.app.config import ConfigurationError, Settings
from backend.app.genie.llm import LlmRequest
from backend.app.genie.llm_context import build_llm_messages
from backend.app.genie.llm_errors import (
    GenieLlmAuthError,
    GenieLlmConfigError,
    GenieLlmOutputError,
    GenieLlmRateLimitError,
    GenieLlmRequestError,
    GenieLlmTimeoutError,
    GenieLlmUnavailableError,
)
from backend.app.genie.llm_tools import LlmTurnRequest, ToolDeclaration, ToolFunctionResponse
from backend.app.genie.memory import Conversation, ConversationMessage
from backend.app.genie.provider import build_llm_provider
from backend.app.genie.sarvam import (
    MAX_LLM_ATTEMPTS,
    SarvamProvider,
    validate_sarvam_response,
    validate_sarvam_turn,
)
from backend.app.genie.tool_policy import (
    DEFAULT_SCHEMAS,
    ToolValidationError,
    validate_proposal_batch,
)

TEST_SARVAM_KEY = "test-only-sarvam-api-key-not-for-production"


def _run(coro):
    return asyncio.run(coro)


def _conversation(*turns: tuple[str, str]) -> Conversation:
    now = datetime.now(UTC)
    conversation = Conversation(id="conversation-owned-01", user_id="owner-1")
    for role, content in turns:
        conversation.messages.append(
            ConversationMessage(role=role, content=content, created_at=now)
        )
    return conversation


def _text_response(text: str = "Try the masala dosa.", finish_reason: str = "stop"):
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason=finish_reason,
                message=SimpleNamespace(content=text, tool_calls=None, reasoning_content=None),
            )
        ],
        usage=SimpleNamespace(prompt_tokens=11, completion_tokens=4),
    )


def _tool_call(name: str, arguments: str, call_id: str):
    return SimpleNamespace(
        id=call_id,
        type="function",
        function=SimpleNamespace(name=name, arguments=arguments),
    )


def _tool_response(*calls, finish_reason: str = "tool_calls"):
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason=finish_reason,
                message=SimpleNamespace(
                    content=None,
                    tool_calls=list(calls),
                    reasoning_content="plan the search",
                ),
            )
        ],
        usage=SimpleNamespace(prompt_tokens=20, completion_tokens=8),
    )


class _StubChat:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    async def completions_v2(self, **kwargs):
        self.calls.append(kwargs)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        if callable(outcome):
            return await outcome()
        return outcome


class _StubClient:
    def __init__(self, outcomes):
        self.chat = _StubChat(outcomes)
        self.closed = False

    async def aclose(self):
        self.closed = True


class _RecordingFactory:
    def __init__(self, client):
        self.client = client
        self.kwargs = None

    def __call__(self, **kwargs):
        self.kwargs = kwargs
        return self.client


def _provider(outcomes, **overrides):
    client = _StubClient(outcomes)
    factory = _RecordingFactory(client)
    provider = SarvamProvider(
        api_key=TEST_SARVAM_KEY,
        model="sarvam-105b",
        timeout_seconds=overrides.pop("timeout_seconds", 1),
        max_output_chars=overrides.pop("max_output_chars", 4000),
        client_factory=factory,
        **overrides,
    )
    return provider, client, factory


def _search_declaration() -> ToolDeclaration:
    return ToolDeclaration(
        name="search_restaurants",
        description="Search restaurants",
        parameters=DEFAULT_SCHEMAS["search_restaurants"],
    )


def test_sarvam_provider_requires_an_explicit_api_key():
    with pytest.raises(GenieLlmConfigError):
        SarvamProvider(api_key=None, client_factory=_RecordingFactory(_StubClient([])))
    with pytest.raises(GenieLlmConfigError):
        SarvamProvider(api_key="   ", client_factory=_RecordingFactory(_StubClient([])))


@pytest.mark.parametrize("placeholder", ["<sarvam-api-key>", "sarvam-api-key", "changeme"])
def test_sarvam_provider_rejects_placeholder_keys(placeholder):
    factory = _RecordingFactory(_StubClient([]))
    with pytest.raises(GenieLlmConfigError):
        SarvamProvider(api_key=placeholder, client_factory=factory)
    assert factory.kwargs is None


def test_sarvam_text_generation_uses_v2_and_explicit_key(monkeypatch):
    monkeypatch.setenv("SARVAM_API_KEY", "env-key-must-not-be-used")
    provider, client, factory = _provider([_text_response("pong")])

    async def check():
        result = await provider.generate(
            LlmRequest(
                messages=build_llm_messages(
                    _conversation(("user", "hello"), ("assistant", "hi")),
                    max_messages=20,
                    max_chars=12000,
                )
            )
        )
        await provider.aclose()
        return result

    result = _run(check())
    assert result.text == "pong"
    assert result.model == "sarvam-105b"
    assert result.finish_reason == "stop"
    assert factory.kwargs["api_subscription_key"] == TEST_SARVAM_KEY
    assert factory.kwargs["api_subscription_key"] != "env-key-must-not-be-used"
    assert factory.kwargs["logging"] == {"silent": True}
    call = client.chat.calls[0]
    assert call["model"] == "sarvam-105b"
    assert call["stream"] is False
    assert call["request_options"]["max_retries"] == 0
    assert "tools" not in call
    assert [message["role"] for message in call["messages"]] == ["system", "user", "assistant"]
    assert TEST_SARVAM_KEY not in str(call)


def test_sarvam_function_call_generation_returns_internal_proposals():
    provider, client, _factory = _provider(
        [
            _tool_response(
                _tool_call("search_restaurants", '{"city":"Bengaluru"}', "call-1"),
            )
        ]
    )

    async def check():
        turn = await provider.generate_turn(
            LlmTurnRequest(
                messages=build_llm_messages(
                    _conversation(("user", "find dosa in Bengaluru")),
                    max_messages=20,
                    max_chars=12000,
                ),
                tools=(_search_declaration(),),
            )
        )
        await provider.aclose()
        return turn

    turn = _run(check())
    assert turn.kind == "tool_calls"
    assert turn.proposals[0].name == "search_restaurants"
    assert turn.proposals[0].arguments == {"city": "Bengaluru"}
    assert turn.proposals[0].call_id == "call-1"
    assert turn.input_tokens == 20
    assert turn.output_tokens == 8
    call = client.chat.calls[0]
    assert call["tool_choice"] == "auto"
    assert call["parallel_tool_calls"] is True
    assert call["tools"][0]["function"]["name"] == "search_restaurants"
    assert call["tools"][0]["function"]["parameters"] == DEFAULT_SCHEMAS["search_restaurants"]
    assert turn.replay_content["tool_calls"][0]["id"] == "call-1"


def test_sarvam_forwards_official_tool_names_and_schemas_unchanged():
    declarations = tuple(
        ToolDeclaration(name=name, description=name, parameters=schema)
        for name, schema in DEFAULT_SCHEMAS.items()
    )
    provider, client, _factory = _provider([_text_response("I can help.")])

    async def check():
        turn = await provider.generate_turn(
            LlmTurnRequest(messages=(), tools=declarations)
        )
        await provider.aclose()
        return turn

    turn = _run(check())
    assert turn.kind == "text"
    sent = client.chat.calls[0]["tools"]
    assert [item["function"]["name"] for item in sent] == list(DEFAULT_SCHEMAS)
    assert [item["function"]["parameters"] for item in sent] == list(DEFAULT_SCHEMAS.values())
    assert set(DEFAULT_SCHEMAS) == {
        "search_restaurants",
        "get_menu",
        "add_to_cart",
        "view_cart",
        "preview_order",
        "place_order",
        "track_order",
        "cancel_order",
    }


def test_sarvam_multiple_tool_calls_are_converted():
    provider, _client, _factory = _provider(
        [
            _tool_response(
                _tool_call("search_restaurants", '{"city":"Bengaluru"}', "call-1"),
                _tool_call("get_menu", '{"restaurant_id":"R001"}', "call-2"),
            )
        ]
    )

    async def check():
        turn = await provider.generate_turn(LlmTurnRequest(messages=(), tools=(_search_declaration(),)))
        await provider.aclose()
        return turn

    turn = _run(check())
    assert [proposal.name for proposal in turn.proposals] == ["search_restaurants", "get_menu"]
    assert turn.proposals[1].arguments == {"restaurant_id": "R001"}


def test_sarvam_rejects_more_than_three_tool_calls():
    calls = [
        _tool_call("view_cart", "{}", f"call-{index}")
        for index in range(4)
    ]
    with pytest.raises(GenieLlmOutputError):
        validate_sarvam_turn(
            _tool_response(*calls),
            model="sarvam-105b",
            max_output_chars=4000,
        )


@pytest.mark.parametrize(
    ("response", "reason"),
    [
        (_text_response(""), "empty_content"),
        (_text_response("Try dosa.", finish_reason=""), "missing_finish_reason"),
        (_text_response("Try dosa.", finish_reason="length"), "invalid_finish_reason"),
        (
            _tool_response(_tool_call("search_restaurants", "not-json", "call-1")),
            "invalid_argument_structure",
        ),
        (
            _tool_response(_tool_call("search_restaurants", "[]", "call-1")),
            "invalid_argument_structure",
        ),
        (
            _tool_response(_tool_call("search_restaurants", '{"city":"Bengaluru"}', "")),
            "malformed_tool_proposal",
        ),
        (
            _tool_response(
                *[
                    _tool_call("view_cart", "{}", f"call-{index}")
                    for index in range(4)
                ]
            ),
            "excessive_tool_calls",
        ),
    ],
)
def test_sarvam_rejection_logs_a_safe_reason(response, reason):
    secret = "conversation-secret-should-not-be-logged"
    if response.choices[0].message.content == "":
        response.choices[0].message.reasoning_content = secret
    records: list[str] = []

    class _Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record.getMessage())

    logger = logging.getLogger("twiggy")
    handler = _Capture()
    previous_level = logger.level
    previous_disabled = logger.disabled
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.disabled = False
    try:
        with pytest.raises(GenieLlmOutputError):
            validate_sarvam_turn(response, model="sarvam-105b", max_output_chars=4000)
    finally:
        logger.removeHandler(handler)
        logger.setLevel(previous_level)
        logger.disabled = previous_disabled
    combined = " ".join(records)
    assert f"Sarvam turn rejected: {reason}" in combined
    assert secret not in combined
    assert TEST_SARVAM_KEY not in combined
    assert "Try dosa." not in combined


@pytest.mark.parametrize(
    "arguments",
    ["not-json", "[]", '"Bengaluru"', "1"],
)
def test_sarvam_rejects_malformed_tool_arguments(arguments):
    with pytest.raises(GenieLlmOutputError):
        validate_sarvam_turn(
            _tool_response(_tool_call("search_restaurants", arguments, "call-1")),
            model="sarvam-105b",
            max_output_chars=4000,
        )


def test_sarvam_tool_arguments_are_validated_by_existing_policy():
    turn = validate_sarvam_turn(
        _tool_response(_tool_call("search_restaurants", '{"city":"Bengaluru"}', "call-1")),
        model="sarvam-105b",
        max_output_chars=4000,
    )
    validated = validate_proposal_batch(
        turn.proposals,
        state="collecting",
        schemas={"search_restaurants": DEFAULT_SCHEMAS["search_restaurants"]},
    )
    assert validated[0].name == "search_restaurants"
    assert validated[0].arguments == {"city": "Bengaluru"}

    rejected = validate_sarvam_turn(
        _tool_response(
            _tool_call("search_restaurants", '{"city":"Bengaluru","user_id":"other"}', "call-2")
        ),
        model="sarvam-105b",
        max_output_chars=4000,
    )
    with pytest.raises(ToolValidationError):
        validate_proposal_batch(
            rejected.proposals,
            state="collecting",
            schemas={"search_restaurants": DEFAULT_SCHEMAS["search_restaurants"]},
        )


def test_sarvam_follow_up_sends_tool_results_without_executing_tools():
    provider, client, _factory = _provider(
        [
            _tool_response(_tool_call("search_restaurants", '{"city":"Bengaluru"}', "call-1")),
            _text_response("Found dosa places."),
        ]
    )

    async def check():
        first = await provider.generate_turn(
            LlmTurnRequest(
                messages=build_llm_messages(
                    _conversation(("user", "find dosa")),
                    max_messages=20,
                    max_chars=12000,
                ),
                tools=(_search_declaration(),),
            )
        )
        second = await provider.generate_turn(
            LlmTurnRequest(
                messages=(),
                tools=(_search_declaration(),),
                replay_contents=(
                    {"role": "user", "content": "find dosa"},
                    first.replay_content,
                ),
                function_responses=(
                    ToolFunctionResponse(
                        name="search_restaurants",
                        call_id="call-1",
                        response={"untrusted_tool_result": True, "data": [{"id": "R001"}]},
                    ),
                ),
            )
        )
        await provider.aclose()
        return first, second

    first, second = _run(check())
    assert first.kind == "tool_calls"
    assert second.kind == "text"
    follow_up = client.chat.calls[1]["messages"]
    assert follow_up[-1]["role"] == "tool"
    assert follow_up[-1]["tool_call_id"] == "call-1"
    assert "R001" in follow_up[-1]["content"]
    assert follow_up[-2]["tool_calls"][0]["id"] == "call-1"


def test_sarvam_auth_failure_is_not_retried():
    error = ApiError(status_code=401, body={"error": f"bad key {TEST_SARVAM_KEY}"})
    provider, client, _factory = _provider([error, _text_response("should-not-run")])

    async def check():
        with pytest.raises(GenieLlmAuthError) as caught:
            await provider.generate(LlmRequest(messages=()))
        return str(caught.value)

    message = _run(check())
    assert message == "Sarvam authentication failed"
    assert TEST_SARVAM_KEY not in message
    assert len(client.chat.calls) == 1


def test_sarvam_rate_limit_and_server_errors_retry_then_stop(monkeypatch):
    async def record_sleep(_delay: float) -> None:
        return None

    monkeypatch.setattr("backend.app.genie.sarvam.asyncio.sleep", record_sleep)
    limited = ApiError(status_code=429, body={"error": f"slow {TEST_SARVAM_KEY}"})
    # Retry assertions must outlive synchronous error logging after app tests.
    # This deadline is not the production Sarvam timeout.
    retry_timeout = 10
    provider, client, _factory = _provider(
        [limited, _text_response("after limit")],
        timeout_seconds=retry_timeout,
    )

    async def recover():
        return await provider.generate(LlmRequest(messages=()))

    result = _run(recover())
    assert result.text == "after limit"
    assert len(client.chat.calls) == 2

    provider, client, _factory = _provider(
        [limited, limited, limited, _text_response("too late")],
        timeout_seconds=retry_timeout,
    )

    async def exhausted():
        with pytest.raises(GenieLlmRateLimitError) as caught:
            await provider.generate(LlmRequest(messages=()))
        return str(caught.value)

    message = _run(exhausted())
    assert message == "Sarvam rate limit exceeded"
    assert TEST_SARVAM_KEY not in message
    assert len(client.chat.calls) == 3
    assert MAX_LLM_ATTEMPTS == 3

    unavailable = ApiError(status_code=503, body={"error": "unavailable"})
    provider, client, _factory = _provider(
        [unavailable, unavailable, unavailable],
        timeout_seconds=retry_timeout,
    )

    async def down():
        with pytest.raises(GenieLlmUnavailableError):
            await provider.generate(LlmRequest(messages=()))

    _run(down())
    assert len(client.chat.calls) == 3


def test_sarvam_rejected_request_is_not_retried():
    error = ApiError(status_code=400, body={"error": "bad tools"})
    provider, client, _factory = _provider([error, _text_response("nope")])

    async def check():
        with pytest.raises(GenieLlmRequestError):
            await provider.generate(LlmRequest(messages=()))

    _run(check())
    assert len(client.chat.calls) == 1


def test_sarvam_timeout_is_not_retried():
    async def hang():
        await asyncio.sleep(10)
        return _text_response()

    provider, client, _factory = _provider([hang, _text_response("late")], timeout_seconds=0.05)

    async def check():
        with pytest.raises(GenieLlmTimeoutError) as caught:
            await provider.generate(LlmRequest(messages=()))
        return str(caught.value)

    message = _run(check())
    assert message == "Sarvam request timed out"
    assert len(client.chat.calls) == 1


def test_sarvam_httpx_timeout_maps_without_retry():
    provider, client, _factory = _provider([httpx.ReadTimeout("read timed out")])

    async def check():
        with pytest.raises(GenieLlmTimeoutError):
            await provider.generate(LlmRequest(messages=()))

    _run(check())
    assert len(client.chat.calls) == 1


def test_sarvam_cancellation_propagates_without_mapping():
    started = asyncio.Event()

    async def hang():
        started.set()
        await asyncio.sleep(10)
        return _text_response()

    provider, client, _factory = _provider([hang], timeout_seconds=5)

    async def check():
        task = asyncio.create_task(provider.generate(LlmRequest(messages=())))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await provider.aclose()

    _run(check())
    assert len(client.chat.calls) == 1
    assert client.closed is True


def test_sarvam_cancellation_during_retry_backoff_does_not_retry(monkeypatch):
    started = asyncio.Event()
    real_sleep = asyncio.sleep

    async def cancellable_sleep(_delay: float) -> None:
        started.set()
        await real_sleep(10)

    monkeypatch.setattr("backend.app.genie.sarvam.asyncio.sleep", cancellable_sleep)
    provider, client, _factory = _provider(
        [ApiError(status_code=503, body={"error": "unavailable"}), _text_response("should-not-run")]
    )

    async def check():
        task = asyncio.create_task(provider.generate(LlmRequest(messages=())))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    _run(check())
    assert len(client.chat.calls) == 1


def test_sarvam_errors_and_logs_redact_the_api_key(monkeypatch, caplog):
    async def record_sleep(_delay: float) -> None:
        return None

    monkeypatch.setattr("backend.app.genie.sarvam.asyncio.sleep", record_sleep)
    leaking = RuntimeError(f"provider exploded with {TEST_SARVAM_KEY}")
    # Two synchronous error logs are emitted per retry. Keep the deadline above that cost.
    provider, _client, _factory = _provider(
        [leaking, leaking, leaking],
        timeout_seconds=10,
    )

    async def check():
        with pytest.raises(GenieLlmUnavailableError) as caught:
            await provider.generate(LlmRequest(messages=()))
        return str(caught.value)

    with caplog.at_level(logging.ERROR):
        message = _run(check())
    combined = " ".join(record.getMessage() for record in caplog.records)
    assert TEST_SARVAM_KEY not in message
    assert TEST_SARVAM_KEY not in combined


def test_generate_rejects_function_calls_and_empty_text():
    with pytest.raises(GenieLlmOutputError):
        validate_sarvam_response(
            _tool_response(_tool_call("search_restaurants", "{}", "call-1")),
            model="sarvam-105b",
            max_output_chars=4000,
        )
    with pytest.raises(GenieLlmOutputError):
        validate_sarvam_response(
            _text_response(""),
            model="sarvam-105b",
            max_output_chars=4000,
        )


def test_provider_selection_defaults_to_gemini_and_can_select_sarvam(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://twiggy:test-only-db-password@localhost:5432/twiggy")
    monkeypatch.setenv("JWT_SECRET", "test-only-jwt-secret-not-for-production-or-hs512-rejection-tests")
    monkeypatch.setenv("GEMINI_API_KEY", "test-only-gemini-api-key-not-for-production")
    monkeypatch.setenv("SARVAM_API_KEY", TEST_SARVAM_KEY)
    monkeypatch.delenv("GENIE_LLM_PROVIDER", raising=False)
    settings = Settings(_env_file=None)
    assert settings.genie_llm_provider == "gemini"
    gemini = build_llm_provider(settings)
    assert gemini is not None
    assert type(gemini).__name__ == "GeminiProvider"
    _run(gemini.aclose())

    monkeypatch.setenv("GENIE_LLM_PROVIDER", "sarvam")
    settings = Settings(_env_file=None)
    sarvam = build_llm_provider(settings)
    assert sarvam is not None
    assert type(sarvam).__name__ == "SarvamProvider"
    _run(sarvam.aclose())


def _live_sarvam_key() -> str | None:
    try:
        return Settings().sarvam_api_key
    except (ConfigurationError, ValueError):
        return None


@pytest.mark.skipif(_live_sarvam_key() is None, reason="Live Sarvam key is not configured")
def test_live_sarvam_text_generation():
    settings = Settings()

    async def check():
        async with SarvamProvider(
            api_key=settings.sarvam_api_key,
            model=settings.sarvam_model,
            timeout_seconds=60,
            max_output_chars=settings.genie_llm_max_output_chars,
        ) as provider:
            result = await provider.generate(
                LlmRequest(
                    messages=build_llm_messages(
                        _conversation(("user", "Reply with the single word pong.")),
                        max_messages=20,
                        max_chars=12000,
                    ),
                    timeout_seconds=60,
                )
            )
        key = _live_sarvam_key()
        assert key is not None
        assert result.text
        assert result.finish_reason == "stop"
        assert key not in result.text
        return result

    result = _run(check())
    assert result.model == "sarvam-105b"


@pytest.mark.skipif(_live_sarvam_key() is None, reason="Live Sarvam key is not configured")
def test_live_sarvam_function_call_generation():
    settings = Settings()

    async def check():
        async with SarvamProvider(
            api_key=settings.sarvam_api_key,
            model=settings.sarvam_model,
            timeout_seconds=60,
            max_output_chars=settings.genie_llm_max_output_chars,
        ) as provider:
            turn = await provider.generate_turn(
                LlmTurnRequest(
                    messages=build_llm_messages(
                        _conversation(
                            ("user", "Search restaurants in Bengaluru using search_restaurants.")
                        ),
                        max_messages=20,
                        max_chars=12000,
                    ),
                    tools=(_search_declaration(),),
                    timeout_seconds=60,
                )
            )
        key = _live_sarvam_key()
        assert key is not None
        assert turn.kind == "tool_calls"
        assert turn.proposals
        assert turn.proposals[0].name == "search_restaurants"
        assert isinstance(turn.proposals[0].arguments, dict)
        assert key not in str(turn.proposals[0].arguments)
        return turn

    _run(check())
