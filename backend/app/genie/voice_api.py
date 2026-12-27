"""Authenticated Genie voice routes. Speech stays on the server."""

from __future__ import annotations

import base64
import logging
import re
import time
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import Response, StreamingResponse
from sqlalchemy.orm import Session

from backend.app.config import get_settings
from backend.app.deps import get_current_user, get_db
from backend.app.errors import CommerceError
from backend.app.genie.audio import AudioValidationError, inspect_audio
from backend.app.genie.language import reply_speech_language
from backend.app.genie.memory import ConversationStore
from backend.app.genie.schemas import CONVERSATION_ID_PATTERN
from backend.app.genie.speech import (
    SPEAKER_EN,
    STREAM_CONTENT_TYPE,
    SpeechAuthError,
    SpeechConfigError,
    SpeechError,
    SpeechOutputError,
    SpeechProvider,
    SpeechRateLimitError,
    SpeechRequestError,
    SpeechTimeoutError,
    SpeechUnavailableError,
    speaker_for_language,
)
from backend.app.genie.voice_schemas import (
    VoiceSpeakRequest,
    VoiceTranscribeResponse,
    VoiceWelcomeRequest,
    VoiceWelcomeResponse,
)
from backend.app.models import Profile, User
from backend.app.redact import redact

logger = logging.getLogger("twiggy")
router = APIRouter()
_CONVERSATION_ID = re.compile(CONVERSATION_ID_PATTERN)
_READ_CHUNK = 64 * 1024
_GENERIC_GREETING = (
    "Hello! Welcome back to Twiggy Genie. I'm your personal food-ordering assistant. "
    "What would you like to eat today?"
)


def get_conversation_store(request: Request) -> ConversationStore:
    return request.app.state.genie_store


def get_speech_provider(request: Request) -> SpeechProvider:
    existing = getattr(request.app.state, "genie_speech", None)
    if existing is not None:
        return existing
    try:
        provider = SpeechProvider.from_settings()
    except SpeechConfigError:
        raise CommerceError(503, "Voice is not configured", "speech_provider_unavailable") from None
    request.app.state.genie_speech = provider
    return provider


def greeting_for(display_name: str | None) -> str:
    """Build the spoken welcome from the saved profile name."""
    name = " ".join(display_name.split()) if isinstance(display_name, str) else ""
    if not name:
        return _GENERIC_GREETING
    return (
        f"Hello {name}! Welcome back to Twiggy Genie. I'm your personal food-ordering assistant. "
        "What would you like to eat today?"
    )


@router.post("/api/genie/voice/welcome", response_model=VoiceWelcomeResponse)
async def welcome_voice(
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
    provider: SpeechProvider = Depends(get_speech_provider),
    body: VoiceWelcomeRequest | None = None,
) -> VoiceWelcomeResponse:
    del body
    profile = session.get(Profile, user.id)
    if profile is None:
        raise CommerceError(404, "Profile not found")
    greeting = greeting_for(profile.display_name)
    audio_base64 = ""
    speaker = SPEAKER_EN
    started = time.perf_counter()
    try:
        spoken = await provider.synthesize(
            greeting,
            language_code="en-IN",
            speaker=SPEAKER_EN,
        )
        audio_base64 = base64.b64encode(spoken.audio).decode("ascii")
        speaker = spoken.speaker
        logger.info(
            "Voice welcome WAV completed speaker=%s bytes=%s synthesis_ms=%s",
            speaker,
            len(spoken.audio),
            int((time.perf_counter() - started) * 1000),
        )
    except SpeechError as exc:
        logger.error("Voice welcome audio failed: %s", redact(type(exc).__name__))
    logger.info("Voice welcome completed")
    return VoiceWelcomeResponse(
        greeting=greeting,
        language_code="en-IN",
        speaker=speaker,
        content_type="audio/wav",
        audio_base64=audio_base64,
    )


@router.post("/api/genie/voice/welcome/audio")
async def welcome_voice_audio(
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
    provider: SpeechProvider = Depends(get_speech_provider),
    body: VoiceWelcomeRequest | None = None,
) -> Response:
    del body
    received_at = time.perf_counter()
    profile = session.get(Profile, user.id)
    if profile is None:
        raise CommerceError(404, "Profile not found")
    greeting = greeting_for(profile.display_name)
    speaker = SPEAKER_EN
    stream = _speech_stream(provider, greeting, "en-IN", speaker)
    try:
        first_chunk = await anext(stream)
    except StopAsyncIteration:
        raise CommerceError(502, "Voice service returned an unusable response", "speech_output") from None
    except SpeechError as exc:
        raise _speech_http_error(exc) from None
    first_byte_ms = int((time.perf_counter() - received_at) * 1000)
    logger.info(
        "Voice welcome stream first audio speaker=%s first_byte_ms=%s",
        speaker,
        first_byte_ms,
    )

    async def audio_chunks():
        total = len(first_chunk)
        chunks = 1
        try:
            yield first_chunk
            async for chunk in stream:
                total += len(chunk)
                chunks += 1
                yield chunk
        except SpeechError as exc:
            logger.error("Voice welcome stream failed: %s", redact(type(exc).__name__))
            raise
        finally:
            logger.info(
                "Voice welcome stream completed speaker=%s chunks=%s bytes=%s total_ms=%s",
                speaker,
                chunks,
                total,
                int((time.perf_counter() - received_at) * 1000),
            )

    content_type = getattr(provider, "stream_content_type", STREAM_CONTENT_TYPE)
    return StreamingResponse(
        audio_chunks(),
        media_type=content_type,
        headers={
            "X-Welcome-Greeting": quote(greeting, safe=""),
            "X-Voice-Speaker": speaker,
            "X-Welcome-Language": "en-IN",
            "Cache-Control": "no-store",
        },
    )


@router.post("/api/genie/voice/transcribe", response_model=VoiceTranscribeResponse)
async def transcribe_voice(
    request: Request,
    user: User = Depends(get_current_user),
    provider: SpeechProvider = Depends(get_speech_provider),
    file: UploadFile = File(...),
    language_code: str | None = Form(default=None),
) -> VoiceTranscribeResponse:
    del user
    settings = get_settings()
    audio = await _read_upload(file, settings.genie_voice_max_audio_bytes)
    try:
        inspected = inspect_audio(
            audio,
            content_type=file.content_type,
            filename=file.filename,
            max_audio_bytes=settings.genie_voice_max_audio_bytes,
            max_seconds=settings.genie_voice_max_seconds,
        )
    except AudioValidationError as exc:
        raise CommerceError(_audio_status(str(exc)), str(exc)) from None
    try:
        result = await provider.transcribe(
            inspected.data,
            filename=inspected.filename,
            content_type=inspected.content_type,
            language_code=language_code,
            duration_seconds=inspected.duration_seconds,
        )
    except SpeechError as exc:
        raise _speech_http_error(exc) from None
    logger.info("Voice transcription completed")
    return VoiceTranscribeResponse(
        transcript=result.transcript,
        language_code=result.language_code,
        language_probability=result.language_probability,
    )


@router.post("/api/genie/voice/speak")
async def speak_voice(
    body: VoiceSpeakRequest,
    user: User = Depends(get_current_user),
    store: ConversationStore = Depends(get_conversation_store),
    provider: SpeechProvider = Depends(get_speech_provider),
) -> Response:
    received_at = time.perf_counter()
    if not _CONVERSATION_ID.fullmatch(body.conversation_id):
        raise CommerceError(404, "Conversation not found")
    conversation = store.get_owned(body.conversation_id, user.id)
    reply = _latest_assistant_message(conversation.messages)
    if reply is None:
        raise CommerceError(409, "No assistant reply is available to speak")
    language = reply_speech_language(reply, body.language_code)
    speaker = speaker_for_language(language)
    stream = _speech_stream(provider, reply, language, speaker)
    try:
        first_chunk = await anext(stream)
    except StopAsyncIteration:
        raise CommerceError(502, "Voice service returned an unusable response", "speech_output") from None
    except SpeechError as exc:
        raise _speech_http_error(exc) from None
    first_byte_ms = int((time.perf_counter() - received_at) * 1000)
    logger.info(
        "Voice synthesis first audio language=%s speaker=%s first_byte_ms=%s",
        language,
        speaker,
        first_byte_ms,
    )

    async def audio_chunks():
        total = len(first_chunk)
        chunks = 1
        try:
            yield first_chunk
            async for chunk in stream:
                total += len(chunk)
                chunks += 1
                yield chunk
        except SpeechError as exc:
            logger.error("Voice speech stream failed: %s", redact(type(exc).__name__))
            raise
        finally:
            logger.info(
                "Voice synthesis completed language=%s chunks=%s bytes=%s total_ms=%s",
                language,
                chunks,
                total,
                int((time.perf_counter() - received_at) * 1000),
            )

    content_type = getattr(provider, "stream_content_type", STREAM_CONTENT_TYPE)
    return StreamingResponse(audio_chunks(), media_type=content_type)


async def _read_upload(upload: UploadFile, max_audio_bytes: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await upload.read(_READ_CHUNK)
        if not chunk:
            break
        total += len(chunk)
        if total > max_audio_bytes:
            raise CommerceError(413, "Voice audio is too large")
        chunks.append(chunk)
    return b"".join(chunks)


def _speech_stream(provider: SpeechProvider, reply: str, language: str, speaker: str):
    streamer = getattr(provider, "synthesize_stream", None)
    if callable(streamer):
        return streamer(reply, language_code=language, speaker=speaker)

    async def once():
        spoken = await provider.synthesize(
            reply,
            language_code=language,
            speaker=speaker,
        )
        yield spoken.audio

    return once()


def _latest_assistant_message(messages: list) -> str | None:
    for message in reversed(messages):
        if getattr(message, "role", None) == "assistant":
            content = getattr(message, "content", "")
            if isinstance(content, str) and content.strip():
                return content
    return None


def _audio_status(detail: str) -> int:
    if detail == "Voice audio is too large":
        return 413
    if detail == "Voice audio format is not supported":
        return 415
    return 422


def _speech_http_error(exc: SpeechError) -> CommerceError:
    logger.error("Voice speech request failed: %s", redact(type(exc).__name__))
    if isinstance(exc, SpeechConfigError):
        return CommerceError(503, "Voice is not configured", "speech_provider_unavailable")
    if isinstance(exc, SpeechAuthError):
        return CommerceError(503, "Voice authentication failed", "speech_authentication_failure")
    if isinstance(exc, SpeechTimeoutError):
        return CommerceError(504, "Voice request timed out", "speech_timeout")
    if isinstance(exc, SpeechRateLimitError):
        return CommerceError(503, "Voice rate limit exceeded", "speech_rate_limit")
    if isinstance(exc, SpeechUnavailableError):
        return CommerceError(503, "Voice service is unavailable", "speech_provider_unavailable")
    if isinstance(exc, SpeechOutputError):
        return CommerceError(502, "Voice service returned an unusable response", "speech_output")
    if isinstance(exc, SpeechRequestError):
        return CommerceError(422, str(exc))
    return CommerceError(503, "Voice service is unavailable", "speech_provider_unavailable")
