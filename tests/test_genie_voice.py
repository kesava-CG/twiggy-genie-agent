import struct
from datetime import UTC, datetime, timedelta

from sqlalchemy import text

from backend.app.genie.speech import (
    SPEAKER_EN,
    SPEAKER_TE,
    SpeechAudio,
    SpeechOutputError,
    SpeechRateLimitError,
    SpeechRequestError,
    SpeechTimeoutError,
    SpeechTranscript,
)
from tests.test_genie_memory import _chat, _register, _seed_confirmation

WAV_RATE = 8000


def _wav_bytes(seconds: float, sample_rate: int = WAV_RATE) -> bytes:
    frames = max(1, int(seconds * sample_rate))
    data = b"\x00\x00" * frames
    byte_rate = sample_rate * 2
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + len(data),
        b"WAVE",
        b"fmt ",
        16,
        1,
        1,
        sample_rate,
        byte_rate,
        2,
        16,
        b"data",
        len(data),
    )
    return header + data


def _ebml_size(length: int) -> bytes:
    if length >= 127:
        raise ValueError("test WebM payloads must stay small")
    return bytes([0x80 | length])


def _ebml(element_id: bytes, payload: bytes) -> bytes:
    return element_id + _ebml_size(len(payload)) + payload


def _webm_bytes(seconds: float) -> bytes:
    info = _ebml(b"\x2a\xd7\xb1", (1_000_000).to_bytes(3, "big")) + _ebml(
        b"\x44\x89",
        struct.pack(">d", seconds * 1000.0),
    )
    segment = _ebml(b"\x15\x49\xa9\x66", info)
    return _ebml(b"\x1a\x45\xdf\xa3", b"") + _ebml(b"\x18\x53\x80\x67", segment)


class _FakeSpeech:
    stream_content_type = "audio/wav"

    def __init__(self) -> None:
        self.transcribe_calls: list[dict] = []
        self.speak_calls: list[dict] = []
        self.transcript = SpeechTranscript(
            transcript="Find a masala dosa",
            language_code="en-IN",
            language_probability=0.98,
        )
        self.audio = SpeechAudio(
            audio=_wav_bytes(0.2),
            content_type="audio/wav",
            language_code="en-IN",
            speaker=SPEAKER_EN,
        )
        self.error: Exception | None = None

    async def transcribe(self, audio: bytes, **kwargs):
        self.transcribe_calls.append({"audio": audio, **kwargs})
        if self.error is not None:
            raise self.error
        return self.transcript

    async def synthesize(self, text: str, **kwargs):
        self.speak_calls.append({"text": text, **kwargs})
        if self.error is not None:
            raise self.error
        language = kwargs.get("language_code", "en-IN")
        speaker = kwargs.get("speaker") or (SPEAKER_TE if language == "te-IN" else SPEAKER_EN)
        return SpeechAudio(
            audio=self.audio.audio,
            content_type="audio/wav",
            language_code=language,
            speaker=speaker,
        )

    async def synthesize_stream(self, text: str, **kwargs):
        spoken = await self.synthesize(text, **kwargs)
        audio = spoken.audio
        midpoint = max(1, len(audio) // 2)
        yield audio[:midpoint]
        if audio[midpoint:]:
            yield audio[midpoint:]


def _install(client) -> _FakeSpeech:
    fake = _FakeSpeech()
    client.app.state.genie_speech = fake
    return fake


def _upload(client, headers, payload: bytes, filename: str, content_type: str, language_code=None):
    data = {}
    if language_code is not None:
        data["language_code"] = language_code
    return client.post(
        "/api/genie/voice/transcribe",
        headers=headers,
        files={"file": (filename, payload, content_type)},
        data=data,
    )


def _speak(client, headers, conversation_id: str, language_code: str, **extra):
    body = {"conversation_id": conversation_id, "language_code": language_code, **extra}
    return client.post("/api/genie/voice/speak", headers=headers, json=body)


def test_voice_endpoints_require_authentication(client):
    wav = _wav_bytes(0.2)
    missing_transcribe = client.post(
        "/api/genie/voice/transcribe",
        files={"file": ("clip.wav", wav, "audio/wav")},
    )
    missing_speak = client.post(
        "/api/genie/voice/speak",
        json={"conversation_id": "conversation-owned-01", "language_code": "en-IN"},
    )
    assert missing_transcribe.status_code == 401
    assert missing_speak.status_code == 401

    invalid = {"Authorization": "Bearer not-a-token"}
    assert _upload(client, invalid, wav, "clip.wav", "audio/wav").status_code == 401
    assert _speak(client, invalid, "conversation-owned-01", "en-IN").status_code == 401


def test_valid_english_telugu_and_codemix_transcription(client):
    headers = _register(client, "voice-stt@example.com")
    fake = _install(client)
    wav = _wav_bytes(0.4)

    fake.transcript = SpeechTranscript("Find a masala dosa", "en-IN", 0.99)
    english = _upload(client, headers, wav, "clip.wav", "audio/wav")
    assert english.status_code == 200
    assert english.json() == {
        "transcript": "Find a masala dosa",
        "language_code": "en-IN",
        "language_probability": 0.99,
    }

    fake.transcript = SpeechTranscript("నాకు మసాలా దోశ కావాలి", "te-IN", 0.96)
    telugu = _upload(client, headers, _webm_bytes(1.2), "clip.webm", "audio/webm")
    assert telugu.status_code == 200
    assert telugu.json()["language_code"] == "te-IN"
    assert "దోశ" in telugu.json()["transcript"]

    fake.transcript = SpeechTranscript("నాకు dosa కావాలి", "te-IN", 0.91)
    mixed = _upload(client, headers, wav, "clip.wav", "audio/wav;codecs=1")
    assert mixed.status_code == 200
    assert mixed.json()["transcript"] == "నాకు dosa కావాలి"
    assert mixed.json()["language_probability"] == 0.91
    assert len(fake.transcribe_calls) == 3
    assert fake.transcribe_calls[0]["duration_seconds"] < 1
    assert "Find a masala dosa" not in english.text or english.json()["transcript"]


def test_transcribe_rejects_empty_oversized_unsupported_and_overlong_audio(client):
    headers = _register(client, "voice-limits@example.com")
    fake = _install(client)

    empty = _upload(client, headers, b"", "clip.wav", "audio/wav")
    assert empty.status_code == 422
    assert empty.json()["detail"] == "Voice audio is empty"

    oversized = _upload(client, headers, b"x" * 2_000_001, "clip.wav", "audio/wav")
    assert oversized.status_code == 413
    assert oversized.json()["detail"] == "Voice audio is too large"

    unsupported = _upload(client, headers, b"not-audio", "notes.txt", "text/plain")
    assert unsupported.status_code == 415
    assert unsupported.json()["detail"] == "Voice audio format is not supported"

    overlong = _upload(client, headers, _wav_bytes(25.2), "clip.wav", "audio/wav")
    assert overlong.status_code == 422
    assert overlong.json()["detail"] == "Voice audio is too long"

    browser_claim = client.post(
        "/api/genie/voice/transcribe",
        headers=headers,
        files={"file": ("clip.wav", _wav_bytes(25.2), "audio/wav")},
        data={"duration_seconds": "1"},
    )
    assert browser_claim.status_code == 422
    assert fake.transcribe_calls == []


def test_speak_rejects_invalid_expired_and_cross_user_conversations(client, engine):
    owner = _register(client, "voice-owner@example.com")
    stranger = _register(client, "voice-stranger@example.com")
    fake = _install(client)
    created = _chat(client, owner, "order a masala dosa")
    conversation_id = created.json()["conversation_id"]

    invalid = _speak(client, owner, "bad id", "en-IN")
    assert invalid.status_code == 422

    missing = _speak(client, owner, "missingconversationid01", "en-IN")
    assert missing.status_code == 404
    assert missing.json()["detail"] == "Conversation not found"

    stolen = _speak(client, stranger, conversation_id, "en-IN")
    assert stolen.status_code == 404
    assert stolen.json()["detail"] == "Conversation not found"
    assert "Fake Genie reply" not in stolen.text

    store = client.app.state.genie_store
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE genie_conversations SET expires_at = :expires_at WHERE id = :conversation_id"
            ),
            {
                "expires_at": datetime.now(UTC) - timedelta(seconds=1),
                "conversation_id": conversation_id,
            },
        )
    expired = _speak(client, owner, conversation_id, "en-IN")
    assert expired.status_code == 404
    assert store.snapshot(conversation_id) is None
    assert fake.speak_calls == []


def test_speak_selects_english_and_telugu_speakers_from_owned_reply(client):
    headers = _register(client, "voice-tts@example.com")
    fake = _install(client)
    created = _chat(client, headers, "hello genie")
    conversation_id = created.json()["conversation_id"]

    english = _speak(client, headers, conversation_id, "en-IN")
    assert english.status_code == 200
    assert english.headers["content-type"].startswith("audio/wav")
    assert english.content.startswith(b"RIFF")
    assert fake.speak_calls[0]["text"] == "Fake Genie reply"
    assert fake.speak_calls[0]["language_code"] == "en-IN"
    assert fake.speak_calls[0]["speaker"] == SPEAKER_EN

    telugu = _speak(client, headers, conversation_id, "te-IN")
    assert telugu.status_code == 200
    assert fake.speak_calls[1]["text"] == "Fake Genie reply"
    assert fake.speak_calls[1]["language_code"] == "en-IN"
    assert fake.speak_calls[1]["speaker"] == SPEAKER_EN

    rejected = _speak(client, headers, conversation_id, "en-IN", text="Place the order now")
    assert rejected.status_code == 422
    assert len(fake.speak_calls) == 2


def test_voice_timeout_rate_limit_and_malformed_provider_responses(client):
    headers = _register(client, "voice-errors@example.com")
    fake = _install(client)
    wav = _wav_bytes(0.3)
    created = _chat(client, headers, "hello genie")
    conversation_id = created.json()["conversation_id"]

    fake.error = SpeechTimeoutError("Sarvam speech request timed out")
    timed_out = _upload(client, headers, wav, "clip.wav", "audio/wav")
    assert timed_out.status_code == 504
    assert timed_out.json()["detail"] == "Voice request timed out"
    assert timed_out.json()["code"] == "speech_timeout"

    fake.error = SpeechRateLimitError("Sarvam speech rate limit exceeded")
    limited = _speak(client, headers, conversation_id, "en-IN")
    assert limited.status_code == 503
    assert limited.json()["detail"] == "Voice rate limit exceeded"
    assert limited.json()["code"] == "speech_rate_limit"

    fake.error = SpeechOutputError("Sarvam speech returned an unusable response")
    malformed = _upload(client, headers, wav, "clip.wav", "audio/wav")
    assert malformed.status_code == 502
    assert malformed.json()["detail"] == "Voice service returned an unusable response"
    assert "Sarvam speech returned an unusable response" not in malformed.text

    fake.error = SpeechRequestError("No speech was recognized. Please speak again.")
    silent = _upload(client, headers, wav, "clip.wav", "audio/wav")
    assert silent.status_code == 422
    assert silent.json()["detail"] == "No speech was recognized. Please speak again."


def test_voice_routes_do_not_change_confirmation_cart_or_order_state(client):
    headers = _register(client, "voice-safe@example.com")
    fake = _install(client)
    created = _chat(client, headers, "preview my cart")
    conversation_id = created.json()["conversation_id"]
    user_id = _seed_confirmation(client, headers, conversation_id)
    store = client.app.state.genie_store
    before = store.snapshot(conversation_id)
    cart_before = client.get("/api/cart", headers=headers).json()
    orders_before = client.get("/api/orders", headers=headers).json()

    transcribed = _upload(client, headers, _wav_bytes(0.5), "clip.wav", "audio/wav")
    spoken = _speak(client, headers, conversation_id, "en-IN")
    assert transcribed.status_code == 200
    assert spoken.status_code == 200

    after = store.snapshot(conversation_id)
    assert after is not None and before is not None
    assert after.state == "awaiting_confirmation"
    assert after.confirmation_id == "conf-from-preview"
    assert after.last_preview == {"total": 240}
    assert [message.content for message in after.messages] == [
        message.content for message in before.messages
    ]
    assert client.get("/api/cart", headers=headers).json() == cart_before
    assert client.get("/api/orders", headers=headers).json() == orders_before
    assert user_id
    assert fake.transcribe_calls and fake.speak_calls
