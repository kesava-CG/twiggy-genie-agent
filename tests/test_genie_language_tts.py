"""Language consistency and streaming TTS coverage with mocked providers."""

from itertools import count

from backend.app.genie.fake_llm import FakeLlmProvider
from backend.app.genie.language import (
    is_code_mixed,
    reply_speech_language,
    reply_style,
    resolve_turn_language,
    restore_display_name,
)
from backend.app.genie.llm_tools import ToolProposal
from backend.app.genie.ordering import preview_reply
from backend.app.genie.speech import SPEAKER_EN, SPEAKER_TE, SpeechAudio, SpeechUnavailableError
from tests.test_genie_voice import _FakeSpeech, _speak, _wav_bytes

_KEY_COUNTER = count(1)
DISH_ID = "D1889"


def _register(client, email: str, **overrides):
    body = {
        "email": email,
        "password": "correct-horse",
        "diet": "nonveg",
        "allergens": [],
        "city": "Hyderabad",
        "budget": 5000,
        "address": "12 MG Road",
        "lat": 17.3850,
        "lng": 78.4867,
    }
    body.update(overrides)
    response = client.post("/api/auth/register", json=body)
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def _chat(
    client,
    headers,
    message: str,
    conversation_id: str | None = None,
    language_code: str | None = None,
    idempotency_key: str | None = None,
):
    payload = {"message": message}
    if conversation_id is not None:
        payload["conversation_id"] = conversation_id
    if language_code is not None:
        payload["language_code"] = language_code
    request_headers = dict(headers)
    request_headers["Idempotency-Key"] = idempotency_key or f"lang-{next(_KEY_COUNTER):04d}"
    return client.post("/api/genie/chat", headers=request_headers, json=payload)


def _use_llm(client, llm: FakeLlmProvider) -> None:
    client.app.state.genie_llm = llm


def _reply(response) -> str:
    return response.json()["messages"][-1]["content"]


def _install_speech(client) -> _FakeSpeech:
    fake = _FakeSpeech()
    fake.audio = SpeechAudio(
        audio=_wav_bytes(0.2),
        content_type="audio/wav",
        language_code="en-IN",
        speaker=SPEAKER_EN,
    )
    client.app.state.genie_speech = fake
    return fake


def test_current_turn_language_ignores_stale_metadata():
    assert resolve_turn_language("నాకు చికెన్ బిర్యానీ కావాలి") == "te-IN"
    assert resolve_turn_language("I want chicken biryani.") == "en-IN"
    assert resolve_turn_language("I want chicken biryani.", "te-IN") == "en-IN"
    assert resolve_turn_language("నాకు special biryani కావాలి", "en-IN") == "te-IN"
    assert resolve_turn_language("naku chicken biryani kavali", "en-IN") == "te-IN"
    assert resolve_turn_language("Show my cart.", "te-IN") == "en-IN"
    assert is_code_mixed("నాకు special biryani కావాలి")
    assert reply_style("నాకు special biryani కావాలి", "te-IN") == "mixed"
    assert reply_style("I want chicken biryani.", "te-IN") == "english"
    assert reply_speech_language("ఎన్ని పోర్షన్లు కావాలి?", "en-IN") == "te-IN"
    assert reply_speech_language("Would you prefer special?", "te-IN") == "en-IN"
    assert reply_speech_language("సరే, special Hyderabadi Chicken Biryani.", "en-IN") == "en-IN"
    assert reply_speech_language("దయచేసి Hyderabadi Chicken Biryani ఎంచుకోండి.", "en-IN") == "te-IN"
    assert restore_display_name("బాను, మీకు biryani కావాలి.", "Bhanu").startswith("Bhanu")
    assert restore_display_name("రాహుల్, cart చూపించు.", "Rahul").startswith("Rahul")


def test_telugu_english_mixed_and_language_switches_follow_the_current_turn(client):
    headers = _register(client, "lang-switch@example.com", display_name="Bhanu")
    speech = _install_speech(client)

    telugu_llm = FakeLlmProvider(turns=["మీకు ఏ రెస్టారెంట్ కావాలి?"])
    _use_llm(client, telugu_llm)
    telugu = _chat(client, headers, "నాకు చికెన్ బిర్యానీ కావాలి", language_code="te-IN")
    assert telugu.status_code == 200, telugu.text
    assert "Telugu" in telugu_llm.turn_requests[0].system_instruction
    assert "Do not answer a clear Telugu query in English" in telugu_llm.turn_requests[0].system_instruction
    assert "బిర్యానీ" in _reply(telugu) or "రెస్టారెంట్" in _reply(telugu)
    conversation_id = telugu.json()["conversation_id"]
    spoken_te = _speak(client, headers, conversation_id, "en-IN")
    assert spoken_te.status_code == 200
    assert speech.speak_calls[-1]["language_code"] == "te-IN"
    assert speech.speak_calls[-1]["speaker"] == SPEAKER_TE

    english_llm = FakeLlmProvider(turns=["Would you like regular or special?"])
    _use_llm(client, english_llm)
    english = _chat(
        client,
        headers,
        "I want chicken biryani.",
        conversation_id=conversation_id,
        language_code="te-IN",
    )
    assert english.status_code == 200, english.text
    instruction = english_llm.turn_requests[0].system_instruction
    assert "The latest user turn is English" in instruction
    assert "Switch response language immediately" in instruction
    assert "Would you like regular or special?" in _reply(english)
    spoken_en = _speak(client, headers, conversation_id, "te-IN")
    assert spoken_en.status_code == 200
    assert speech.speak_calls[-1]["language_code"] == "en-IN"
    assert speech.speak_calls[-1]["speaker"] == SPEAKER_EN

    mixed_llm = FakeLlmProvider(turns=["సరే, special biryani చూద్దాం."])
    _use_llm(client, mixed_llm)
    mixed = _chat(
        client,
        headers,
        "నాకు special biryani కావాలి",
        conversation_id=conversation_id,
        language_code="te-IN",
    )
    assert mixed.status_code == 200, mixed.text
    mixed_instruction = mixed_llm.turn_requests[0].system_instruction
    assert "code-mixed" in mixed_instruction
    assert "special biryani" in _reply(mixed)
    spoken_mixed = _speak(client, headers, conversation_id, "en-IN")
    assert spoken_mixed.status_code == 200
    assert speech.speak_calls[-1]["language_code"] == reply_speech_language(_reply(mixed))
    assert speech.speak_calls[-1]["speaker"] == (
        SPEAKER_TE if speech.speak_calls[-1]["language_code"] == "te-IN" else SPEAKER_EN
    )

    back_to_telugu = FakeLlmProvider(turns=["ఒక పోర్షన్ చాలా?"])
    _use_llm(client, back_to_telugu)
    switched = _chat(
        client,
        headers,
        "ఒకటి చాలు",
        conversation_id=conversation_id,
        language_code="en-IN",
    )
    assert switched.status_code == 200
    assert "The latest user turn is Telugu" in back_to_telugu.turn_requests[0].system_instruction


def test_typed_language_and_display_names_stay_isolated(client):
    bhanu = _register(client, "lang-bhanu@example.com", display_name="Bhanu")
    rahul = _register(client, "lang-rahul@example.com", display_name="Rahul")

    bhanu_te = FakeLlmProvider(turns=["బాను, ఏమి కావాలి?"])
    _use_llm(client, bhanu_te)
    telugu = _chat(client, bhanu, "నాకు దోశ కావాలి")
    assert telugu.status_code == 200
    assert "Bhanu" in bhanu_te.turn_requests[0].system_instruction
    assert "Rahul" not in bhanu_te.turn_requests[0].system_instruction
    assert "Bhanu" in _reply(telugu)
    assert "Rahul" not in _reply(telugu)
    assert "బాను" not in _reply(telugu)

    rahul_en = FakeLlmProvider(turns=["Hello రాహుల్, what would you like?"])
    _use_llm(client, rahul_en)
    english = _chat(client, rahul, "Show my cart.")
    assert english.status_code == 200
    assert "The latest user turn is English" in rahul_en.turn_requests[0].system_instruction
    assert "Rahul" in rahul_en.turn_requests[0].system_instruction
    assert "Bhanu" not in _reply(english)
    assert "రాహుల్" not in _reply(english)
    assert "Your cart is empty" in _reply(english)


def test_telugu_order_preview_requires_the_english_word_yes(client):
    headers = _register(client, "lang-preview@example.com", display_name="Bhanu")
    added = client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": DISH_ID, "quantity": 1},
    )
    assert added.status_code == 200, added.text
    _use_llm(client, FakeLlmProvider(turns=[(ToolProposal(name="preview_order", arguments={}),)]))
    preview = _chat(client, headers, "నా కార్ట్ ప్రివ్యూ చెయ్యి", language_code="te-IN")
    assert preview.status_code == 200, preview.text
    reply = _reply(preview)
    assert preview.json()["state"] == "awaiting_confirmation"
    assert "yes" in reply
    assert "Say yes in English" in reply
    assert "ఇంగ్లీష్" in reply
    assert "okay" not in reply.lower()
    assert client.get("/api/orders", headers=headers).json() == []

    blocked = _chat(client, headers, "సరే", conversation_id=preview.json()["conversation_id"])
    assert blocked.status_code == 200
    assert blocked.json()["state"] == "awaiting_confirmation"
    assert client.get("/api/orders", headers=headers).json() == []
    assert "yes" in _reply(blocked)

    english_preview = preview_reply(
        {
            "total": 286,
            "eta_minutes": 30,
            "restaurant_name": "Tiffin Express 76",
            "delivery_address": "12 MG Road",
            "items": [{"name": "Hyderabadi Chicken Biryani (Special)", "quantity": 1}],
        }
    )
    assert "Say yes in English" in english_preview


def test_speak_streams_owned_reply_once_and_keeps_chunk_order(client):
    headers = _register(client, "lang-stream@example.com")
    speech = _install_speech(client)
    created = _chat(client, headers, "hello genie")
    conversation_id = created.json()["conversation_id"]
    spoken = _speak(client, headers, conversation_id, "te-IN")
    assert spoken.status_code == 200
    assert spoken.headers["content-type"].startswith("audio/")
    assert spoken.content.startswith(b"RIFF")
    assert len(speech.speak_calls) == 1
    assert speech.speak_calls[0]["text"] == "Fake Genie reply"
    assert speech.speak_calls[0]["language_code"] == "en-IN"
    midpoint = max(1, len(speech.audio.audio) // 2)
    assert spoken.content == speech.audio.audio
    assert spoken.content[:midpoint] + spoken.content[midpoint:] == speech.audio.audio


def test_tts_failure_does_not_repeat_chat_or_place_an_order(client):
    headers = _register(client, "lang-tts-fail@example.com")
    speech = _install_speech(client)
    created = _chat(client, headers, "hello genie")
    conversation_id = created.json()["conversation_id"]
    before = client.get(f"/api/genie/conversations/{conversation_id}", headers=headers).json()
    speech.error = SpeechUnavailableError("Sarvam speech provider is unavailable")
    failed = _speak(client, headers, conversation_id, "en-IN")
    assert failed.status_code == 503
    after = client.get(f"/api/genie/conversations/{conversation_id}", headers=headers).json()
    assert after["messages"] == before["messages"]
    assert client.get("/api/orders", headers=headers).json() == []
    speech.error = None
    retried = _speak(client, headers, conversation_id, "en-IN")
    assert retried.status_code == 200
    again = client.get(f"/api/genie/conversations/{conversation_id}", headers=headers).json()
    assert again["messages"] == before["messages"]
    assert len(speech.speak_calls) == 2
    assert client.get("/api/cart", headers=headers).json()["items"] == []
