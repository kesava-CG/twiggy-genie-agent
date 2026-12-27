"""Sarvam Saaras STT and Bulbul TTS adapter. Credentials stay on the server."""

from __future__ import annotations

import asyncio
import base64
import binascii
import logging
import random
import time
from dataclasses import dataclass
from typing import Any, Self

import httpx
from sarvamai import AsyncSarvamAI
from sarvamai.core.api_error import ApiError

from backend.app.config import (
    DEFAULT_SARVAM_SPEECH_TIMEOUT_SECONDS,
    DEFAULT_SARVAM_STT_LANGUAGE,
    DEFAULT_SARVAM_STT_MODE,
    DEFAULT_SARVAM_STT_MODEL,
    DEFAULT_SARVAM_TTS_MODEL,
    get_settings,
    usable_sarvam_api_key,
)
from backend.app.redact import redact

logger = logging.getLogger("twiggy")

SPEAKER_EN = "sanchita_en_companion"
SPEAKER_TE = "kavitha_te_conversation"
ALLOWED_SPEAKERS = frozenset({SPEAKER_EN, SPEAKER_TE})
TTS_LANGUAGES = frozenset({"en-IN", "te-IN"})
STT_LANGUAGES = frozenset({"unknown", "en-IN", "te-IN"})
MAX_TTS_CHARS = 2500
STREAM_CONTENT_TYPE = "audio/mpeg"
STREAM_AUDIO_CODEC = "mp3"
MAX_SPEECH_ATTEMPTS = 3
_RETRY_BACKOFF_BASE_SECONDS = 1.0
_RETRY_BACKOFF_MAX_SECONDS = 8.0
_RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}
_AUTH_STATUS = {401, 403}
_TIMEOUT_TYPES = (TimeoutError, httpx.TimeoutException)
_TRANSPORT_TYPES = (httpx.HTTPError, OSError)
_CONFIG = "Sarvam speech provider is not configured"
_AUTH = "Sarvam speech authentication failed"
_TIMEOUT = "Sarvam speech request timed out"
_RATE_LIMIT = "Sarvam speech rate limit exceeded"
_UNAVAILABLE = "Sarvam speech provider is unavailable"
_REQUEST = "Sarvam speech request was rejected"
_OUTPUT = "Sarvam speech returned an unusable response"
_EMPTY_SPEECH = "No speech was recognized. Please speak again."
_AUDIO = "Voice audio is empty or too large"
_TEXT = "Speech text is empty or too long"
_LANGUAGE = "Speech language is not supported"
_SPEAKER = "Speech speaker is not supported"
_REQUEST_OPTIONS = {"max_retries": 0}


class SpeechError(Exception):
    """A Sarvam speech operation failed. The message never includes credentials."""


class SpeechConfigError(SpeechError):
    """The speech provider is missing a usable API key or model setting."""


class SpeechAuthError(SpeechError):
    """Sarvam rejected the configured speech credentials."""


class SpeechTimeoutError(SpeechError):
    """The speech request exceeded the overall deadline."""


class SpeechRateLimitError(SpeechError):
    """Sarvam returned a speech rate-limit response."""


class SpeechUnavailableError(SpeechError):
    """Sarvam speech failed with a transient server error."""


class SpeechRequestError(SpeechError):
    """The speech request was invalid or rejected."""


class SpeechOutputError(SpeechError):
    """Sarvam returned an unusable speech response."""


@dataclass(frozen=True)
class SpeechTranscript:
    """Validated Saaras transcription. Audio bytes are not retained."""

    transcript: str
    language_code: str | None
    language_probability: float | None
    request_id: str | None = None


@dataclass(frozen=True)
class SpeechAudio:
    """Validated Bulbul audio. The payload stays in memory."""

    audio: bytes
    content_type: str
    language_code: str
    speaker: str
    request_id: str | None = None


class SpeechProvider:
    """Server-side Saaras and Bulbul client. Uploaded audio is never written to disk."""

    def __init__(
        self,
        *,
        api_key: str | None,
        stt_model: str | None = None,
        tts_model: str | None = None,
        stt_mode: str | None = None,
        stt_language: str | None = None,
        timeout_seconds: float | None = None,
        max_audio_bytes: int | None = None,
        max_seconds: int | None = None,
        client_factory: Any | None = None,
    ) -> None:
        settings = get_settings()
        key = usable_sarvam_api_key(api_key)
        if key is None:
            raise SpeechConfigError(_CONFIG)
        self._api_key = key
        self._stt_model = (stt_model or settings.sarvam_stt_model or DEFAULT_SARVAM_STT_MODEL).strip()
        self._tts_model = (tts_model or settings.sarvam_tts_model or DEFAULT_SARVAM_TTS_MODEL).strip()
        self._stt_mode = (stt_mode or settings.sarvam_stt_mode or DEFAULT_SARVAM_STT_MODE).strip()
        self._stt_language = (
            stt_language or settings.sarvam_stt_language or DEFAULT_SARVAM_STT_LANGUAGE
        ).strip()
        if self._stt_model != DEFAULT_SARVAM_STT_MODEL or self._tts_model != DEFAULT_SARVAM_TTS_MODEL:
            raise SpeechConfigError(_CONFIG)
        if self._stt_mode not in {"transcribe", "translate", "verbatim", "translit", "codemix"}:
            raise SpeechConfigError(_CONFIG)
        if self._stt_language not in STT_LANGUAGES:
            raise SpeechConfigError(_CONFIG)
        self._timeout_seconds = (
            timeout_seconds
            if timeout_seconds is not None
            else settings.sarvam_speech_timeout_seconds or DEFAULT_SARVAM_SPEECH_TIMEOUT_SECONDS
        )
        if self._timeout_seconds <= 0:
            raise SpeechConfigError(_CONFIG)
        self._max_audio_bytes = (
            max_audio_bytes if max_audio_bytes is not None else settings.genie_voice_max_audio_bytes
        )
        self._max_seconds = max_seconds if max_seconds is not None else settings.genie_voice_max_seconds
        if self._max_audio_bytes < 1 or self._max_seconds < 1 or self._max_seconds > 30:
            raise SpeechConfigError(_CONFIG)
        factory = client_factory or AsyncSarvamAI
        self._client = factory(
            api_subscription_key=self._api_key,
            timeout=self._timeout_seconds,
            logging={"silent": True},
        )
        self._closed = False

    @classmethod
    def from_settings(cls, **overrides: Any) -> SpeechProvider:
        settings = get_settings()
        return cls(
            api_key=settings.sarvam_api_key,
            stt_model=settings.sarvam_stt_model,
            tts_model=settings.sarvam_tts_model,
            stt_mode=settings.sarvam_stt_mode,
            stt_language=settings.sarvam_stt_language,
            timeout_seconds=settings.sarvam_speech_timeout_seconds,
            max_audio_bytes=settings.genie_voice_max_audio_bytes,
            max_seconds=settings.genie_voice_max_seconds,
            **overrides,
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None:
        await self.aclose()

    async def transcribe(
        self,
        audio: bytes,
        *,
        filename: str = "clip.webm",
        content_type: str = "audio/webm",
        language_code: str | None = None,
        duration_seconds: float | None = None,
        timeout_seconds: float | None = None,
    ) -> SpeechTranscript:
        payload = _validated_audio(
            audio,
            max_audio_bytes=self._max_audio_bytes,
            max_seconds=self._max_seconds,
            duration_seconds=duration_seconds,
        )
        language = (language_code or self._stt_language).strip()
        if language not in STT_LANGUAGES:
            raise SpeechRequestError(_LANGUAGE)
        safe_name = filename.strip() or "clip.webm"
        safe_type = content_type.strip() or "application/octet-stream"
        response = await self._invoke(
            timeout_seconds=timeout_seconds,
            call=lambda: self._client.speech_to_text.transcribe(
                file=(safe_name, payload, safe_type),
                model=self._stt_model,
                mode=self._stt_mode,
                language_code=language,
                request_options=dict(_REQUEST_OPTIONS),
            ),
        )
        return validate_transcript(response)

    async def synthesize(
        self,
        text: str,
        *,
        language_code: str,
        speaker: str | None = None,
        timeout_seconds: float | None = None,
    ) -> SpeechAudio:
        cleaned = text.strip() if isinstance(text, str) else ""
        if not cleaned or len(cleaned) > MAX_TTS_CHARS:
            raise SpeechRequestError(_TEXT)
        language = language_code.strip() if isinstance(language_code, str) else ""
        if language not in TTS_LANGUAGES:
            raise SpeechRequestError(_LANGUAGE)
        voice = speaker_for_language(language, speaker)
        response = await self._invoke(
            timeout_seconds=timeout_seconds,
            call=lambda: self._client.text_to_speech.convert(
                text=cleaned,
                language_code=language,
                model=self._tts_model,
                speaker=voice,
                output_audio_codec="wav",
                request_options=dict(_REQUEST_OPTIONS),
            ),
        )
        return validate_speech_audio(response, language_code=language, speaker=voice)

    async def synthesize_stream(
        self,
        text: str,
        *,
        language_code: str,
        speaker: str | None = None,
        timeout_seconds: float | None = None,
    ):
        """Yield Bulbul audio chunks as Sarvam produces them."""
        cleaned = text.strip() if isinstance(text, str) else ""
        if not cleaned or len(cleaned) > MAX_TTS_CHARS:
            raise SpeechRequestError(_TEXT)
        language = language_code.strip() if isinstance(language_code, str) else ""
        if language not in TTS_LANGUAGES:
            raise SpeechRequestError(_LANGUAGE)
        voice = speaker_for_language(language, speaker)
        if self._closed:
            raise SpeechUnavailableError(_UNAVAILABLE)
        timeout = timeout_seconds if timeout_seconds is not None else self._timeout_seconds
        deadline = time.monotonic() + timeout
        yielded = False
        last_error: SpeechError | None = None
        last_failure: BaseException | None = None
        for attempt in range(1, MAX_SPEECH_ATTEMPTS + 1):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise SpeechTimeoutError(_TIMEOUT)
            started = time.perf_counter()
            first_at: float | None = None
            chunks = 0
            total = 0
            try:
                stream = self._client.text_to_speech.convert_stream(
                    text=cleaned,
                    language_code=language,
                    model=self._tts_model,
                    speaker=voice,
                    output_audio_codec=STREAM_AUDIO_CODEC,
                    request_options=dict(_REQUEST_OPTIONS),
                )
                logger.info(
                    "Sarvam TTS stream started language=%s speaker=%s attempt=%s",
                    language,
                    voice,
                    attempt,
                )
                async for chunk in stream:
                    if time.monotonic() > deadline:
                        raise SpeechTimeoutError(_TIMEOUT)
                    if not isinstance(chunk, (bytes, bytearray)) or not chunk:
                        continue
                    if first_at is None:
                        first_at = time.perf_counter()
                        logger.info(
                            "Sarvam TTS stream first chunk language=%s wait_ms=%s",
                            language,
                            int((first_at - started) * 1000),
                        )
                    chunks += 1
                    total += len(chunk)
                    yielded = True
                    yield bytes(chunk)
                if chunks == 0:
                    raise SpeechOutputError(_OUTPUT)
                logger.info(
                    "Sarvam TTS stream completed language=%s chunks=%s bytes=%s first_ms=%s total_ms=%s",
                    language,
                    chunks,
                    total,
                    int(((first_at or started) - started) * 1000),
                    int((time.perf_counter() - started) * 1000),
                )
                return
            except asyncio.CancelledError:
                raise
            except SpeechError:
                if yielded:
                    raise
                raise
            except TimeoutError as exc:
                logger.error("Sarvam speech request failed: %s", type(exc).__name__)
                if yielded:
                    raise SpeechTimeoutError(_TIMEOUT) from None
                raise SpeechTimeoutError(_TIMEOUT) from None
            except (ApiError, *_TIMEOUT_TYPES, *_TRANSPORT_TYPES, RuntimeError, TypeError, ValueError) as exc:
                last_failure = exc
                last_error = _map_provider_error(exc)
                logger.error("Sarvam speech request failed: %s", _provider_failure_summary(exc))
                if yielded or not _is_retryable(exc, last_error):
                    raise last_error from None
            if attempt >= MAX_SPEECH_ATTEMPTS:
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise SpeechTimeoutError(_TIMEOUT)
            await asyncio.sleep(min(_retry_delay_seconds(attempt, last_failure), remaining))
        if last_error is not None:
            raise last_error
        raise SpeechUnavailableError(_UNAVAILABLE)

    async def _invoke(self, *, timeout_seconds: float | None, call: Any) -> Any:
        if self._closed:
            raise SpeechUnavailableError(_UNAVAILABLE)
        timeout = timeout_seconds if timeout_seconds is not None else self._timeout_seconds
        deadline = time.monotonic() + timeout
        last_error: SpeechError | None = None
        last_failure: BaseException | None = None
        for attempt in range(1, MAX_SPEECH_ATTEMPTS + 1):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise SpeechTimeoutError(_TIMEOUT)
            try:
                return await asyncio.wait_for(call(), timeout=remaining)
            except asyncio.CancelledError:
                raise
            except TimeoutError as exc:
                logger.error("Sarvam speech request failed: %s", type(exc).__name__)
                raise SpeechTimeoutError(_TIMEOUT) from None
            except (ApiError, *_TIMEOUT_TYPES, *_TRANSPORT_TYPES, RuntimeError, TypeError, ValueError) as exc:
                last_failure = exc
                last_error = _map_provider_error(exc)
                logger.error("Sarvam speech request failed: %s", _provider_failure_summary(exc))
                if not _is_retryable(exc, last_error):
                    raise last_error from None
            if attempt >= MAX_SPEECH_ATTEMPTS:
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise SpeechTimeoutError(_TIMEOUT)
            await asyncio.sleep(min(_retry_delay_seconds(attempt, last_failure), remaining))
        if last_error is not None:
            raise last_error
        raise SpeechUnavailableError(_UNAVAILABLE)

    async def aclose(self) -> None:
        if self._closed:
            return
        self._closed = True
        client = self._client
        self._client = None
        self._api_key = ""
        if client is None:
            return
        closer = getattr(client, "aclose", None)
        if callable(closer):
            result = closer()
            if asyncio.iscoroutine(result):
                await result
            return
        wrapper = getattr(client, "_client_wrapper", None)
        http = getattr(wrapper, "httpx_client", None)
        inner = getattr(http, "httpx_client", None)
        aclose = getattr(inner, "aclose", None)
        if callable(aclose):
            await aclose()


def speaker_for_language(language_code: str, speaker: str | None = None) -> str:
    """Return an explicit confirmed speaker for English or Telugu speech."""
    if speaker is not None:
        chosen = speaker.strip()
        if chosen not in ALLOWED_SPEAKERS:
            raise SpeechRequestError(_SPEAKER)
        return chosen
    if language_code == "te-IN":
        return SPEAKER_TE
    if language_code == "en-IN":
        return SPEAKER_EN
    raise SpeechRequestError(_LANGUAGE)


def validate_transcript(response: Any) -> SpeechTranscript:
    """Accept only a non-empty Saaras transcript and safe language metadata."""
    transcript = getattr(response, "transcript", None)
    if not isinstance(transcript, str):
        raise SpeechOutputError(_OUTPUT)
    cleaned = redact(transcript).strip()
    if not cleaned:
        raise SpeechRequestError(_EMPTY_SPEECH)
    language_code = getattr(response, "language_code", None)
    if language_code is not None and not isinstance(language_code, str):
        raise SpeechOutputError(_OUTPUT)
    if isinstance(language_code, str):
        language_code = language_code.strip() or None
    probability = getattr(response, "language_probability", None)
    if probability is not None:
        if isinstance(probability, bool) or not isinstance(probability, (int, float)):
            raise SpeechOutputError(_OUTPUT)
        probability = float(probability)
        if probability < 0 or probability > 1:
            raise SpeechOutputError(_OUTPUT)
    request_id = getattr(response, "request_id", None)
    if request_id is not None and not isinstance(request_id, str):
        request_id = None
    return SpeechTranscript(
        transcript=cleaned,
        language_code=language_code,
        language_probability=probability,
        request_id=request_id,
    )


def validate_speech_audio(response: Any, *, language_code: str, speaker: str) -> SpeechAudio:
    """Decode the first Bulbul audio payload and reject empty or malformed audio."""
    audios = getattr(response, "audios", None)
    if not isinstance(audios, list) or not audios:
        raise SpeechOutputError(_OUTPUT)
    encoded = audios[0]
    if not isinstance(encoded, str) or not encoded.strip():
        raise SpeechOutputError(_OUTPUT)
    try:
        audio = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        raise SpeechOutputError(_OUTPUT) from None
    if not audio:
        raise SpeechOutputError(_OUTPUT)
    request_id = getattr(response, "request_id", None)
    if request_id is not None and not isinstance(request_id, str):
        request_id = None
    return SpeechAudio(
        audio=audio,
        content_type="audio/wav",
        language_code=language_code,
        speaker=speaker,
        request_id=request_id,
    )


def _validated_audio(
    audio: bytes,
    *,
    max_audio_bytes: int,
    max_seconds: int,
    duration_seconds: float | None,
) -> bytes:
    if not isinstance(audio, (bytes, bytearray)) or not audio:
        raise SpeechRequestError(_AUDIO)
    if len(audio) > max_audio_bytes:
        raise SpeechRequestError(_AUDIO)
    if duration_seconds is not None:
        if isinstance(duration_seconds, bool) or not isinstance(duration_seconds, (int, float)):
            raise SpeechRequestError(_AUDIO)
        if duration_seconds <= 0 or duration_seconds > max_seconds:
            raise SpeechRequestError(_AUDIO)
    return bytes(audio)


def _status_code(exc: BaseException) -> int | None:
    code = getattr(exc, "status_code", None)
    if isinstance(code, int):
        return code
    code = getattr(exc, "code", None)
    return code if isinstance(code, int) else None


def _provider_failure_summary(exc: BaseException) -> str:
    parts = [type(exc).__name__]
    status = _status_code(exc)
    if status is not None:
        parts.append(f"status={status}")
    retry_after = _retry_after_seconds(exc)
    if retry_after is not None:
        parts.append(f"retry_after={retry_after}")
    return redact(" ".join(parts))


def _map_provider_error(exc: BaseException) -> SpeechError:
    if isinstance(exc, SpeechError):
        return exc
    if isinstance(exc, _TIMEOUT_TYPES):
        return SpeechTimeoutError(_TIMEOUT)
    status = _status_code(exc)
    if status in _AUTH_STATUS:
        return SpeechAuthError(_AUTH)
    if status == 429:
        return SpeechRateLimitError(_RATE_LIMIT)
    if status in _RETRYABLE_STATUS or isinstance(exc, _TRANSPORT_TYPES):
        return SpeechUnavailableError(_UNAVAILABLE)
    if status is not None and 400 <= status < 500:
        return SpeechRequestError(_REQUEST)
    logger.error("Sarvam speech provider failed: %s", redact(type(exc).__name__))
    return SpeechUnavailableError(_UNAVAILABLE)


def _is_retryable(exc: BaseException, mapped: SpeechError) -> bool:
    if isinstance(
        mapped,
        (SpeechAuthError, SpeechRequestError, SpeechOutputError, SpeechTimeoutError),
    ):
        return False
    status = _status_code(exc)
    return status in _RETRYABLE_STATUS or isinstance(
        mapped, (SpeechRateLimitError, SpeechUnavailableError)
    )


def _retry_after_seconds(exc: BaseException | None) -> float | None:
    headers = getattr(exc, "headers", None)
    if not isinstance(headers, dict):
        return None
    raw = headers.get("Retry-After")
    if raw is None:
        raw = headers.get("retry-after")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if value < 0:
        return None
    return value


def _retry_delay_seconds(failed_attempt: int, exc: BaseException | None = None) -> float:
    retry_after = _retry_after_seconds(exc)
    if retry_after is not None:
        return min(retry_after, _RETRY_BACKOFF_MAX_SECONDS)
    ceiling = min(
        _RETRY_BACKOFF_MAX_SECONDS,
        _RETRY_BACKOFF_BASE_SECONDS * (2 ** (failed_attempt - 1)),
    )
    return random.uniform(0, ceiling)
