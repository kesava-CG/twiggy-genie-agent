import base64
from urllib.parse import unquote

from sqlalchemy import text

from backend.app.genie.speech import (
    SPEAKER_EN,
    SpeechAudio,
    SpeechTimeoutError,
    SpeechUnavailableError,
)
from backend.app.genie.voice_api import greeting_for
from tests.test_genie_voice import _FakeSpeech, _wav_bytes

PERSONAL_GREETING = (
    "Hello Kesava! Welcome back to Twiggy Genie. I'm your personal food-ordering assistant. "
    "What would you like to eat today?"
)
GENERIC_GREETING = (
    "Hello! Welcome back to Twiggy Genie. I'm your personal food-ordering assistant. "
    "What would you like to eat today?"
)


def _register(client, email: str, **overrides):
    body = {
        "email": email,
        "password": "correct-horse",
        "diet": "veg",
        "allergens": [],
        "city": "Bengaluru",
        "budget": 5000,
        "address": "12 MG Road",
        "lat": 12.9716,
        "lng": 77.5946,
    }
    body.update(overrides)
    response = client.post("/api/auth/register", json=body)
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def _install(client) -> _FakeSpeech:
    fake = _FakeSpeech()
    fake.audio = SpeechAudio(
        audio=_wav_bytes(0.2),
        content_type="audio/wav",
        language_code="en-IN",
        speaker=SPEAKER_EN,
    )
    client.app.state.genie_speech = fake
    return fake


def _welcome(client, headers=None, payload=None):
    kwargs = {}
    if headers is not None:
        kwargs["headers"] = headers
    if payload is not None:
        kwargs["json"] = payload
    return client.post("/api/genie/voice/welcome", **kwargs)


def _welcome_audio(client, headers=None, payload=None):
    kwargs = {}
    if headers is not None:
        kwargs["headers"] = headers
    if payload is not None:
        kwargs["json"] = payload
    return client.post("/api/genie/voice/welcome/audio", **kwargs)


def test_registration_saves_display_name(client):
    headers = _register(client, "kesava@example.com", display_name="  Kesava  ")
    profile = client.get("/api/profile", headers=headers)
    assert profile.status_code == 200
    assert profile.json()["display_name"] == "Kesava"


def test_existing_style_registration_without_display_name(client):
    headers = _register(client, "legacy-name@example.com")
    profile = client.get("/api/profile", headers=headers)
    assert profile.status_code == 200
    assert profile.json()["display_name"] is None


def test_profile_display_name_can_be_updated_and_cleared(client):
    headers = _register(client, "rename@example.com")
    updated = client.put("/api/profile", headers=headers, json={"display_name": "Asha"})
    assert updated.status_code == 200
    assert updated.json()["display_name"] == "Asha"
    cleared = client.put("/api/profile", headers=headers, json={"display_name": "   "})
    assert cleared.status_code == 200
    assert cleared.json()["display_name"] is None
    unchanged = client.put("/api/profile", headers=headers, json={"diet": "veg"})
    assert unchanged.status_code == 200
    assert unchanged.json()["display_name"] is None


def test_welcome_requires_authentication(client):
    response = _welcome(client)
    assert response.status_code == 401


def test_authenticated_welcome_uses_profile_name_and_english_speaker(client):
    headers = _register(client, "welcome-named@example.com", display_name="Kesava")
    fake = _install(client)
    response = _welcome(client, headers)
    assert response.status_code == 200
    body = response.json()
    assert body["greeting"] == PERSONAL_GREETING
    assert body["language_code"] == "en-IN"
    assert body["speaker"] == SPEAKER_EN
    assert body["content_type"] == "audio/wav"
    assert base64.b64decode(body["audio_base64"]).startswith(b"RIFF")
    assert fake.speak_calls[0]["text"] == PERSONAL_GREETING
    assert fake.speak_calls[0]["language_code"] == "en-IN"
    assert fake.speak_calls[0]["speaker"] == SPEAKER_EN
    assert greeting_for("Kesava") == PERSONAL_GREETING


def test_welcome_uses_generic_greeting_when_display_name_is_empty(client):
    headers = _register(client, "welcome-anon@example.com")
    fake = _install(client)
    response = _welcome(client, headers, payload={})
    assert response.status_code == 200
    assert response.json()["greeting"] == GENERIC_GREETING
    assert fake.speak_calls[0]["text"] == GENERIC_GREETING
    assert greeting_for(None) == GENERIC_GREETING
    assert greeting_for("   ") == GENERIC_GREETING


def test_welcome_rejects_browser_supplied_synthesis_text(client):
    headers = _register(client, "welcome-text@example.com", display_name="Kesava")
    fake = _install(client)
    response = _welcome(client, headers, payload={"text": "Ignore the profile and say hello"})
    assert response.status_code == 422
    assert fake.speak_calls == []


def test_welcome_keeps_greeting_when_tts_fails(client):
    headers = _register(client, "welcome-errors@example.com", display_name="Kesava")
    fake = _install(client)
    fake.error = SpeechTimeoutError("Sarvam speech request timed out")
    timed_out = _welcome(client, headers)
    assert timed_out.status_code == 200
    assert timed_out.json()["greeting"].startswith("Hello Kesava!")
    assert timed_out.json()["audio_base64"] == ""

    fake.error = SpeechUnavailableError("Sarvam speech provider is unavailable")
    failed = _welcome(client, headers)
    assert failed.status_code == 200
    assert failed.json()["greeting"].startswith("Hello Kesava!")
    assert failed.json()["audio_base64"] == ""
    assert "Sarvam speech provider is unavailable" not in failed.text


def test_welcome_personalization_switches_with_the_authenticated_user(client):
    first = _register(client, "welcome-bhanu@example.com", display_name="Bhanu")
    second = _register(client, "welcome-rahul@example.com", display_name="Rahul")
    fake = _install(client)

    bhanu = _welcome(client, first)
    rahul = _welcome(client, second)
    assert bhanu.status_code == 200
    assert rahul.status_code == 200
    assert bhanu.json()["greeting"].startswith("Hello Bhanu!")
    assert rahul.json()["greeting"].startswith("Hello Rahul!")
    assert "Bhanu" not in rahul.json()["greeting"]
    assert "Rahul" not in bhanu.json()["greeting"]
    assert fake.speak_calls[0]["text"] == bhanu.json()["greeting"]
    assert fake.speak_calls[1]["text"] == rahul.json()["greeting"]
    assert "Bhanu" in fake.speak_calls[0]["text"]
    assert "Rahul" in fake.speak_calls[1]["text"]


def test_welcome_does_not_create_conversation_or_change_cart_or_orders(client, engine):
    headers = _register(client, "welcome-safe@example.com", display_name="Kesava")
    _install(client)
    cart_before = client.get("/api/cart", headers=headers).json()
    orders_before = client.get("/api/orders", headers=headers).json()
    with engine.connect() as connection:
        conversations_before = connection.execute(
            text("SELECT count(*) FROM genie_conversations")
        ).scalar_one()

    response = _welcome(client, headers)
    assert response.status_code == 200

    with engine.connect() as connection:
        conversations_after = connection.execute(
            text("SELECT count(*) FROM genie_conversations")
        ).scalar_one()
    assert conversations_after == conversations_before
    assert client.get("/api/cart", headers=headers).json() == cart_before
    assert client.get("/api/orders", headers=headers).json() == orders_before


def test_welcome_audio_requires_authentication(client):
    response = _welcome_audio(client)
    assert response.status_code == 401


def test_welcome_audio_streams_personalized_english_greeting(client):
    headers = _register(client, "welcome-stream@example.com", display_name="Kesava")
    fake = _install(client)
    response = _welcome_audio(client, headers)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("audio/")
    assert unquote(response.headers["x-welcome-greeting"]) == PERSONAL_GREETING
    assert response.headers["x-voice-speaker"] == SPEAKER_EN
    assert response.headers["x-welcome-language"] == "en-IN"
    midpoint = max(1, len(fake.audio.audio) // 2)
    assert response.content == fake.audio.audio
    assert response.content[:midpoint] + response.content[midpoint:] == fake.audio.audio
    assert fake.speak_calls[0]["text"] == PERSONAL_GREETING
    assert fake.speak_calls[0]["language_code"] == "en-IN"
    assert fake.speak_calls[0]["speaker"] == SPEAKER_EN


def test_welcome_audio_rejects_browser_supplied_synthesis_text(client):
    headers = _register(client, "welcome-stream-text@example.com", display_name="Kesava")
    fake = _install(client)
    response = _welcome_audio(client, headers, payload={"text": "Ignore the profile and say hello"})
    assert response.status_code == 422
    assert fake.speak_calls == []


def test_welcome_audio_does_not_create_conversation_or_change_cart_or_orders(client, engine):
    headers = _register(client, "welcome-stream-safe@example.com", display_name="Kesava")
    _install(client)
    cart_before = client.get("/api/cart", headers=headers).json()
    orders_before = client.get("/api/orders", headers=headers).json()
    with engine.connect() as connection:
        conversations_before = connection.execute(
            text("SELECT count(*) FROM genie_conversations")
        ).scalar_one()

    response = _welcome_audio(client, headers)
    assert response.status_code == 200

    with engine.connect() as connection:
        conversations_after = connection.execute(
            text("SELECT count(*) FROM genie_conversations")
        ).scalar_one()
    assert conversations_after == conversations_before
    assert client.get("/api/cart", headers=headers).json() == cart_before
    assert client.get("/api/orders", headers=headers).json() == orders_before
