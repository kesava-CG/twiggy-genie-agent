import asyncio
import base64
import logging
from types import SimpleNamespace

import httpx
import pytest
from pydantic import ValidationError
from sarvamai.core.api_error import ApiError

from backend.app.config import (
    DEFAULT_GENIE_VOICE_MAX_AUDIO_BYTES,
    DEFAULT_GENIE_VOICE_MAX_SECONDS,
    DEFAULT_SARVAM_SPEECH_TIMEOUT_SECONDS,
    DEFAULT_SARVAM_STT_LANGUAGE,
    DEFAULT_SARVAM_STT_MODE,
    DEFAULT_SARVAM_STT_MODEL,
    DEFAULT_SARVAM_TTS_MODEL,
    ConfigurationError,
    Settings,
    get_settings,
)
from backend.app.genie.speech import (
    SPEAKER_EN,
    SPEAKER_TE,
    SpeechAuthError,
    SpeechConfigError,
    SpeechOutputError,
    SpeechProvider,
    SpeechRateLimitError,
    SpeechRequestError,
    SpeechTimeoutError,
    SpeechUnavailableError,
    speaker_for_language,
    validate_speech_audio,
    validate_transcript,
)
from tests.conftest import TEST_JWT_SECRET

TEST_SARVAM_KEY = "test-only-sarvam-api-key-not-for-production"
TEST_DATABASE_URL = "postgresql+psycopg://twiggy:test-only-db-password@localhost:5432/twiggy"
WAV_BYTES = b"RIFF$\x00\x00\x00WAVEfmt "
WAV_B64 = base64.b64encode(WAV_BYTES).decode("ascii")


def _run(coro):
    return asyncio.run(coro)


def _transcript(
    text: str = "Find a masala dosa",
    *,
    language_code: str | None = "en-IN",
    language_probability: float | None = 0.97,
):
    return SimpleNamespace(
        transcript=text,
        language_code=language_code,
        language_probability=language_probability,
        request_id="stt-1",
    )


def _speech(audio: str = WAV_B64):
    return SimpleNamespace(audios=[audio], request_id="tts-1")


class _StubSpeechToText:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    async def transcribe(self, **kwargs):
        self.calls.append(kwargs)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        if callable(outcome):
            return await outcome()
        return outcome


class _StubTextToSpeech:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    async def convert(self, **kwargs):
        self.calls.append(kwargs)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        if callable(outcome):
            return await outcome()
        return outcome

    async def convert_stream(self, **kwargs):
        self.calls.append(kwargs)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        for chunk in outcome:
            yield chunk


class _StubClient:
    def __init__(self, *, stt=None, tts=None):
        self.speech_to_text = _StubSpeechToText(stt or [])
        self.text_to_speech = _StubTextToSpeech(tts or [])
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


def _provider(*, stt=None, tts=None, **overrides):
    client = _StubClient(stt=stt, tts=tts)
    factory = _RecordingFactory(client)
    provider = SpeechProvider(
        api_key=TEST_SARVAM_KEY,
        stt_model=overrides.pop("stt_model", DEFAULT_SARVAM_STT_MODEL),
        tts_model=overrides.pop("tts_model", DEFAULT_SARVAM_TTS_MODEL),
        stt_mode=overrides.pop("stt_mode", DEFAULT_SARVAM_STT_MODE),
        stt_language=overrides.pop("stt_language", DEFAULT_SARVAM_STT_LANGUAGE),
        timeout_seconds=overrides.pop("timeout_seconds", 1),
        max_audio_bytes=overrides.pop("max_audio_bytes", DEFAULT_GENIE_VOICE_MAX_AUDIO_BYTES),
        max_seconds=overrides.pop("max_seconds", DEFAULT_GENIE_VOICE_MAX_SECONDS),
        client_factory=factory,
        **overrides,
    )
    return provider, client, factory


def test_speech_settings_defaults(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.setenv("JWT_SECRET", TEST_JWT_SECRET)
    monkeypatch.delenv("SARVAM_STT_MODEL", raising=False)
    monkeypatch.delenv("SARVAM_TTS_MODEL", raising=False)
    monkeypatch.delenv("SARVAM_STT_MODE", raising=False)
    monkeypatch.delenv("SARVAM_STT_LANGUAGE", raising=False)
    monkeypatch.delenv("SARVAM_SPEECH_TIMEOUT_SECONDS", raising=False)
    monkeypatch.delenv("GENIE_VOICE_MAX_AUDIO_BYTES", raising=False)
    monkeypatch.delenv("GENIE_VOICE_MAX_SECONDS", raising=False)
    settings = Settings(_env_file=None)
    assert settings.sarvam_stt_model == "saaras:v4"
    assert settings.sarvam_tts_model == "bulbul:v4-flash"
    assert settings.sarvam_stt_mode == "codemix"
    assert settings.sarvam_stt_language == "unknown"
    assert settings.sarvam_speech_timeout_seconds == DEFAULT_SARVAM_SPEECH_TIMEOUT_SECONDS
    assert settings.genie_voice_max_audio_bytes == 2_000_000
    assert settings.genie_voice_max_seconds == 25


def test_speech_settings_reject_invalid_models_and_limits(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.setenv("JWT_SECRET", TEST_JWT_SECRET)
    monkeypatch.setenv("SARVAM_STT_MODEL", "saaras:v3")
    with pytest.raises(ValidationError, match="SARVAM_STT_MODEL"):
        Settings(_env_file=None)

    monkeypatch.setenv("SARVAM_STT_MODEL", "saaras:v4")
    monkeypatch.setenv("SARVAM_TTS_MODEL", "bulbul:v3")
    with pytest.raises(ValidationError, match="SARVAM_TTS_MODEL"):
        Settings(_env_file=None)

    monkeypatch.setenv("SARVAM_TTS_MODEL", "bulbul:v4-flash")
    monkeypatch.setenv("SARVAM_SPEECH_TIMEOUT_SECONDS", "0")
    with pytest.raises(ConfigurationError) as caught:
        get_settings()
    assert "sarvam_speech_timeout_seconds" in str(caught.value)
    assert TEST_SARVAM_KEY not in str(caught.value)


def test_speech_provider_requires_a_usable_api_key():
    with pytest.raises(SpeechConfigError):
        SpeechProvider(api_key=None, client_factory=_RecordingFactory(_StubClient()))
    with pytest.raises(SpeechConfigError):
        SpeechProvider(api_key="   ", client_factory=_RecordingFactory(_StubClient()))
    with pytest.raises(SpeechConfigError):
        SpeechProvider(api_key="<sarvam-api-key>", client_factory=_RecordingFactory(_StubClient()))


def test_speech_provider_rejects_invalid_model_configuration():
    factory = _RecordingFactory(_StubClient())
    with pytest.raises(SpeechConfigError):
        SpeechProvider(api_key=TEST_SARVAM_KEY, stt_model="saaras:v3", client_factory=factory)
    with pytest.raises(SpeechConfigError):
        SpeechProvider(api_key=TEST_SARVAM_KEY, tts_model="bulbul:v3", client_factory=factory)
    with pytest.raises(SpeechConfigError):
        SpeechProvider(api_key=TEST_SARVAM_KEY, timeout_seconds=0, client_factory=factory)
    assert factory.kwargs is None


def test_successful_stt_uses_saaras_codemix_and_does_not_keep_audio():
    provider, client, factory = _provider(stt=[_transcript("నాకు dosa కావాలి", language_code="te-IN")])

    async def check():
        result = await provider.transcribe(b"webm-bytes", duration_seconds=2.5)
        await provider.aclose()
        return result

    result = _run(check())
    assert result.transcript == "నాకు dosa కావాలి"
    assert result.language_code == "te-IN"
    assert result.language_probability == 0.97
    call = client.speech_to_text.calls[0]
    assert call["model"] == "saaras:v4"
    assert call["mode"] == "codemix"
    assert call["language_code"] == "unknown"
    assert call["file"][1] == b"webm-bytes"
    assert factory.kwargs["api_subscription_key"] == TEST_SARVAM_KEY
    assert TEST_SARVAM_KEY not in str(call)
    assert client.closed is True


def test_successful_tts_selects_english_and_telugu_speakers():
    provider, client, _factory = _provider(tts=[_speech(), _speech()])

    async def check():
        english = await provider.synthesize("Welcome back.", language_code="en-IN")
        telugu = await provider.synthesize(
            "నమస్కారం",
            language_code="te-IN",
            speaker=SPEAKER_TE,
        )
        await provider.aclose()
        return english, telugu

    english, telugu = _run(check())
    assert english.audio == WAV_BYTES
    assert english.speaker == SPEAKER_EN
    assert english.language_code == "en-IN"
    assert telugu.speaker == SPEAKER_TE
    assert client.text_to_speech.calls[0]["model"] == "bulbul:v4-flash"
    assert client.text_to_speech.calls[0]["speaker"] == "sanchita_en_companion"
    assert client.text_to_speech.calls[1]["language_code"] == "te-IN"
    assert client.text_to_speech.calls[1]["speaker"] == "kavitha_te_conversation"
    assert speaker_for_language("en-IN") == SPEAKER_EN
    assert speaker_for_language("te-IN") == SPEAKER_TE


def test_streaming_tts_yields_chunks_in_order_with_configured_voices():
    provider, client, _factory = _provider(tts=[[b"ab", b"cd"], [b"te", b"lu"]])

    async def check():
        english = [
            chunk
            async for chunk in provider.synthesize_stream("Welcome back.", language_code="en-IN")
        ]
        telugu = [
            chunk
            async for chunk in provider.synthesize_stream("నమస్కారం", language_code="te-IN")
        ]
        await provider.aclose()
        return english, telugu

    english, telugu = _run(check())
    assert english == [b"ab", b"cd"]
    assert telugu == [b"te", b"lu"]
    assert client.text_to_speech.calls[0]["model"] == "bulbul:v4-flash"
    assert client.text_to_speech.calls[0]["speaker"] == "sanchita_en_companion"
    assert client.text_to_speech.calls[0]["output_audio_codec"] == "mp3"
    assert client.text_to_speech.calls[1]["language_code"] == "te-IN"
    assert client.text_to_speech.calls[1]["speaker"] == "kavitha_te_conversation"


def test_explicit_speaker_must_be_a_confirmed_voice():
    provider, client, _factory = _provider(tts=[_speech()])

    async def check():
        with pytest.raises(SpeechRequestError, match="speaker"):
            await provider.synthesize("Hello", language_code="en-IN", speaker="shubh")
        result = await provider.synthesize(
            "Hello",
            language_code="en-IN",
            speaker=SPEAKER_TE,
        )
        return result

    result = _run(check())
    assert result.speaker == SPEAKER_TE
    assert len(client.text_to_speech.calls) == 1


def test_empty_oversized_and_overlong_audio_are_rejected_before_stt():
    provider, client, _factory = _provider(stt=[_transcript()], max_audio_bytes=8, max_seconds=25)

    async def check():
        with pytest.raises(SpeechRequestError):
            await provider.transcribe(b"")
        with pytest.raises(SpeechRequestError):
            await provider.transcribe(b"123456789")
        with pytest.raises(SpeechRequestError):
            await provider.transcribe(b"clip", duration_seconds=26)

    _run(check())
    assert client.speech_to_text.calls == []


def test_unsupported_language_and_empty_tts_text_are_rejected():
    provider, client, _factory = _provider(tts=[_speech()], stt=[_transcript()])

    async def check():
        with pytest.raises(SpeechRequestError):
            await provider.transcribe(b"clip", language_code="hi-IN")
        with pytest.raises(SpeechRequestError):
            await provider.synthesize("Hello", language_code="hi-IN")
        with pytest.raises(SpeechRequestError):
            await provider.synthesize("   ", language_code="en-IN")

    _run(check())
    assert client.speech_to_text.calls == []
    assert client.text_to_speech.calls == []


def test_malformed_stt_and_tts_responses_are_rejected():
    with pytest.raises(SpeechRequestError, match="No speech was recognized"):
        validate_transcript(SimpleNamespace(transcript=""))
    with pytest.raises(SpeechOutputError):
        validate_transcript(SimpleNamespace(transcript=None))
    with pytest.raises(SpeechOutputError):
        validate_transcript(_transcript(language_probability=1.5))
    with pytest.raises(SpeechOutputError):
        validate_speech_audio(SimpleNamespace(audios=[]), language_code="en-IN", speaker=SPEAKER_EN)
    with pytest.raises(SpeechOutputError):
        validate_speech_audio(
            SimpleNamespace(audios=["not-base64"]),
            language_code="en-IN",
            speaker=SPEAKER_EN,
        )

    provider, _client, _factory = _provider(stt=[SimpleNamespace(transcript="")], tts=[_speech("%%%")])

    async def check():
        with pytest.raises(SpeechRequestError, match="No speech was recognized"):
            await provider.transcribe(b"clip")
        with pytest.raises(SpeechOutputError):
            await provider.synthesize("Hello", language_code="en-IN")

    _run(check())


def test_speech_timeout_is_not_retried():
    async def hang():
        await asyncio.sleep(10)
        return _transcript()

    provider, client, _factory = _provider(stt=[hang, _transcript()], timeout_seconds=0.05)

    async def check():
        with pytest.raises(SpeechTimeoutError) as caught:
            await provider.transcribe(b"clip")
        return str(caught.value)

    message = _run(check())
    assert message == "Sarvam speech request timed out"
    assert TEST_SARVAM_KEY not in message
    assert len(client.speech_to_text.calls) == 1


def test_speech_auth_and_rejected_requests_are_not_retried():
    auth = ApiError(status_code=401, body={"error": f"bad key {TEST_SARVAM_KEY}"})
    provider, client, _factory = _provider(stt=[auth, _transcript()])

    async def denied():
        with pytest.raises(SpeechAuthError) as caught:
            await provider.transcribe(b"clip")
        return str(caught.value)

    message = _run(denied())
    assert message == "Sarvam speech authentication failed"
    assert TEST_SARVAM_KEY not in message
    assert len(client.speech_to_text.calls) == 1

    rejected = ApiError(status_code=400, body={"error": "bad audio"})
    provider, client, _factory = _provider(tts=[rejected, _speech()])

    async def bad_request():
        with pytest.raises(SpeechRequestError):
            await provider.synthesize("Hello", language_code="en-IN")

    _run(bad_request())
    assert len(client.text_to_speech.calls) == 1


def test_speech_rate_limit_and_server_errors_retry_then_stop(monkeypatch):
    async def record_sleep(_delay: float) -> None:
        return None

    monkeypatch.setattr("backend.app.genie.speech.asyncio.sleep", record_sleep)
    limited = ApiError(status_code=429, body={"error": f"slow {TEST_SARVAM_KEY}"})
    provider, client, _factory = _provider(
        stt=[limited, _transcript("after limit")],
        timeout_seconds=10,
    )

    async def recover():
        return await provider.transcribe(b"clip")

    result = _run(recover())
    assert result.transcript == "after limit"
    assert len(client.speech_to_text.calls) == 2

    provider, client, _factory = _provider(
        tts=[limited, limited, limited, _speech()],
        timeout_seconds=10,
    )

    async def exhausted():
        with pytest.raises(SpeechRateLimitError) as caught:
            await provider.synthesize("Hello", language_code="en-IN")
        return str(caught.value)

    message = _run(exhausted())
    assert message == "Sarvam speech rate limit exceeded"
    assert TEST_SARVAM_KEY not in message
    assert len(client.text_to_speech.calls) == 3

    unavailable = ApiError(status_code=503, body={"error": "unavailable"})
    provider, client, _factory = _provider(
        stt=[unavailable, unavailable, unavailable],
        timeout_seconds=10,
    )

    async def down():
        with pytest.raises(SpeechUnavailableError):
            await provider.transcribe(b"clip")

    _run(down())
    assert len(client.speech_to_text.calls) == 3


def test_speech_transport_timeout_is_mapped():
    provider, client, _factory = _provider(stt=[httpx.TimeoutException("slow")])

    async def check():
        with pytest.raises(SpeechTimeoutError):
            await provider.transcribe(b"clip")

    _run(check())
    assert len(client.speech_to_text.calls) == 1


def test_speech_errors_and_logs_redact_the_api_key(monkeypatch, caplog):
    async def record_sleep(_delay: float) -> None:
        return None

    monkeypatch.setattr("backend.app.genie.speech.asyncio.sleep", record_sleep)
    leaking = RuntimeError(f"provider exploded with {TEST_SARVAM_KEY}")
    provider, _client, _factory = _provider(
        stt=[leaking, leaking, leaking],
        timeout_seconds=10,
    )

    async def check():
        with pytest.raises(SpeechUnavailableError) as caught:
            await provider.transcribe(b"clip")
        return str(caught.value)

    with caplog.at_level(logging.ERROR):
        message = _run(check())
    combined = " ".join(record.getMessage() for record in caplog.records)
    assert TEST_SARVAM_KEY not in message
    assert TEST_SARVAM_KEY not in combined
