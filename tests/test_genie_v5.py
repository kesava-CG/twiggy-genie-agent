"""V5 conversational ordering, confirmation safety, language, and personalization."""

from itertools import count

from backend.app.genie.fake_llm import FakeLlmProvider
from backend.app.genie.llm_errors import GenieLlmTimeoutError
from backend.app.genie.llm_tools import ToolProposal
from backend.app.genie.mcp_client import GenieMcpClient
from backend.app.genie.mcp_errors import GenieMcpConnectionError
from backend.app.genie.ordering import placement_refused
from backend.app.genie.speech import SPEAKER_EN, SPEAKER_TE, SpeechAudio, SpeechTranscript
from tests.test_genie_voice import _FakeSpeech, _speak, _upload, _wav_bytes

_KEY_COUNTER = count(1)
DISH_ID = "D1889"
DISH_NAME = "Hyderabadi Chicken Biryani (Special)"
DISH_PRICE = 286
RESTAURANT_ID = "R076"
RESTAURANT_NAME = "Tiffin Express 76"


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
    request_headers["Idempotency-Key"] = idempotency_key or f"v5-key-{next(_KEY_COUNTER):04d}"
    return client.post("/api/genie/chat", headers=request_headers, json=payload)


def _use_llm(client, llm: FakeLlmProvider) -> None:
    client.app.state.genie_llm = llm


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


def _reply(response) -> str:
    return response.json()["messages"][-1]["content"]


def test_conversational_biryani_flow_uses_real_catalogue_prices(client):
    headers = _register(client, "v5-biryani@example.com", display_name="Bhanu")
    _use_llm(
        client,
        FakeLlmProvider(
            turns=["Would you prefer regular chicken biryani or special chicken biryani?"]
        ),
    )
    first = _chat(client, headers, "I want chicken biryani.")
    assert first.status_code == 200, first.text
    conversation_id = first.json()["conversation_id"]
    assert first.json()["state"] == "awaiting_clarification"
    assert "special chicken biryani" in _reply(first).lower()

    _use_llm(client, FakeLlmProvider(turns=["How many portions would you like?"]))
    second_llm = FakeLlmProvider(turns=["How many portions would you like?"])
    _use_llm(client, second_llm)
    second = _chat(client, headers, "Special chicken biryani.", conversation_id=conversation_id)
    assert "How many portions" in _reply(second)
    remembered = " ".join(message.content for message in second_llm.turn_requests[0].messages)
    assert "I want chicken biryani." in remembered
    assert "Special chicken biryani." in remembered

    _use_llm(
        client,
        FakeLlmProvider(
            turns=[
                (
                    ToolProposal(
                        name="search_restaurants",
                        arguments={"city": "Hyderabad", "cuisine": "Biryani", "min_rating": 4.5},
                    ),
                ),
                (
                    ToolProposal(name="get_menu", arguments={"restaurant_id": RESTAURANT_ID}),
                ),
                (
                    ToolProposal(
                        name="add_to_cart",
                        arguments={"dish_id": DISH_ID, "quantity": 1},
                    ),
                ),
                "Added the special chicken biryani.",
            ]
        ),
    )
    third = _chat(client, headers, "Just one.", conversation_id=conversation_id)
    assert third.status_code == 200, third.text
    cart = client.get("/api/cart", headers=headers).json()
    assert cart["items"][0]["dish_id"] == DISH_ID
    assert cart["items"][0]["name"] == DISH_NAME
    assert cart["items"][0]["unit_price"] == DISH_PRICE
    assert f"₹{DISH_PRICE}" in _reply(third)
    assert DISH_NAME in _reply(third)

    _use_llm(
        client,
        FakeLlmProvider(turns=[(ToolProposal(name="preview_order", arguments={}),)]),
    )
    preview = _chat(client, headers, "preview my cart", conversation_id=conversation_id)
    assert preview.status_code == 200, preview.text
    text = _reply(preview)
    assert preview.json()["state"] == "awaiting_confirmation"
    assert DISH_NAME in text
    assert RESTAURANT_NAME in text
    assert "12 MG Road" in text
    assert f"₹{DISH_PRICE}" in text
    assert "Reply yes to place this order" in text
    assert "Say yes in English" in text
    assert client.get("/api/orders", headers=headers).json() == []


def test_ambiguous_reply_does_not_place_and_english_yes_places_once(client):
    headers = _register(client, "v5-confirm@example.com", display_name="Rahul")
    added = client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": DISH_ID, "quantity": 1},
    )
    assert added.status_code == 200, added.text
    _use_llm(client, FakeLlmProvider(turns=[(ToolProposal(name="preview_order", arguments={}),)]))
    preview = _chat(client, headers, "preview my cart")
    conversation_id = preview.json()["conversation_id"]
    assert preview.json()["state"] == "awaiting_confirmation"

    blocker = FakeLlmProvider(
        turns=[
            (ToolProposal(name="add_to_cart", arguments={"dish_id": DISH_ID, "quantity": 1}),),
            "Added another portion.",
        ]
    )
    _use_llm(client, blocker)
    ambiguous = _chat(client, headers, "ok thanks", conversation_id=conversation_id)
    assert ambiguous.status_code == 200
    assert ambiguous.json()["state"] == "awaiting_confirmation"
    assert "Reply yes" in _reply(ambiguous)
    assert blocker.turn_requests == []
    assert client.get("/api/orders", headers=headers).json() == []
    cart = client.get("/api/cart", headers=headers).json()
    assert cart["items"][0]["quantity"] == 1
    assert cart["total"] == DISH_PRICE

    placed = _chat(
        client,
        headers,
        "yes",
        conversation_id=conversation_id,
        idempotency_key="v5-place-once",
    )
    assert placed.status_code == 200, placed.text
    assert placed.json()["state"] == "ordered"
    orders = client.get("/api/orders", headers=headers).json()
    assert len(orders) == 1

    repeated = _chat(
        client,
        headers,
        "yes",
        conversation_id=conversation_id,
        idempotency_key="v5-place-once",
    )
    assert repeated.status_code == 200
    assert len(client.get("/api/orders", headers=headers).json()) == 1

    again = _chat(client, headers, "yes", conversation_id=conversation_id)
    assert again.status_code == 200
    assert len(client.get("/api/orders", headers=headers).json()) == 1


def test_model_cannot_bypass_confirmation_or_budget_reconfirm(client):
    headers = _register(client, "v5-guard@example.com", budget=200)
    client.post("/api/cart/items", headers=headers, json={"dish_id": DISH_ID, "quantity": 1})
    _use_llm(
        client,
        FakeLlmProvider(turns=[(ToolProposal(name="place_order", arguments={"confirmation_id": "x"}),)]),
    )
    blocked = _chat(client, headers, "place it now")
    assert _reply(blocked) == placement_refused()
    assert client.get("/api/orders", headers=headers).json() == []

    _use_llm(client, FakeLlmProvider(turns=[(ToolProposal(name="preview_order", arguments={}),)]))
    preview = _chat(client, headers, "preview my cart")
    assert preview.json()["state"] == "awaiting_reconfirmation"
    conversation_id = preview.json()["conversation_id"]
    first_yes = _chat(client, headers, "yes", conversation_id=conversation_id)
    assert first_yes.json()["state"] == "awaiting_confirmation"
    assert client.get("/api/orders", headers=headers).json() == []
    second_yes = _chat(client, headers, "yes", conversation_id=conversation_id)
    assert second_yes.json()["state"] == "ordered"


def test_two_users_receive_their_own_names_in_model_context(client):
    bhanu = _register(client, "v5-bhanu@example.com", display_name="Bhanu")
    rahul = _register(client, "v5-rahul@example.com", display_name="Rahul")
    bhanu_llm = FakeLlmProvider(turns=["Hello Bhanu, what would you like to eat?"])
    _use_llm(client, bhanu_llm)
    first = _chat(client, bhanu, "Hi", language_code="en-IN")
    assert first.status_code == 200
    instruction = bhanu_llm.turn_requests[0].system_instruction
    assert "Address the signed-in user as Bhanu." in instruction
    assert "Rahul" not in instruction

    rahul_llm = FakeLlmProvider(turns=["Hello Rahul, what would you like to eat?"])
    _use_llm(client, rahul_llm)
    second = _chat(client, rahul, "Hi", language_code="en-IN")
    assert second.status_code == 200
    instruction = rahul_llm.turn_requests[0].system_instruction
    assert "Address the signed-in user as Rahul." in instruction
    assert "Bhanu" not in instruction
    assert "Bhanu" not in _reply(second)


def test_voice_language_turns_select_matching_tts_speakers(client):
    headers = _register(client, "v5-language@example.com", display_name="Bhanu")
    speech = _install_speech(client)
    wav = _wav_bytes(0.4)

    speech.transcript = SpeechTranscript("I want chicken biryani", "en-IN", 0.99)
    english = _upload(client, headers, wav, "clip.wav", "audio/wav")
    assert english.json()["language_code"] == "en-IN"
    _use_llm(client, FakeLlmProvider(turns=["Would you prefer regular or special?"]))
    english_chat = _chat(
        client,
        headers,
        english.json()["transcript"],
        language_code="en-IN",
    )
    conversation_id = english_chat.json()["conversation_id"]
    spoken_en = _speak(client, headers, conversation_id, "en-IN")
    assert spoken_en.status_code == 200
    assert speech.speak_calls[-1]["language_code"] == "en-IN"
    assert speech.speak_calls[-1]["speaker"] == SPEAKER_EN

    speech.transcript = SpeechTranscript("స్పెషల్ చికెన్ బిర్యానీ", "te-IN", 0.96)
    telugu = _upload(client, headers, wav, "clip.wav", "audio/wav")
    assert telugu.json()["language_code"] == "te-IN"
    telugu_llm = FakeLlmProvider(turns=["ఎన్ని పోర్షన్లు కావాలి?"])
    _use_llm(client, telugu_llm)
    telugu_chat = _chat(
        client,
        headers,
        telugu.json()["transcript"],
        conversation_id=conversation_id,
        language_code="te-IN",
    )
    assert telugu_chat.status_code == 200
    assert "Telugu" in telugu_llm.turn_requests[0].system_instruction
    spoken_te = _speak(client, headers, conversation_id, "te-IN")
    assert spoken_te.status_code == 200
    assert speech.speak_calls[-1]["language_code"] == "te-IN"
    assert speech.speak_calls[-1]["speaker"] == SPEAKER_TE
    assert "బిర్యానీ" in telugu.json()["transcript"]

    speech.transcript = SpeechTranscript("నాకు special biryani కావాలి", "te-IN", 0.93)
    mixed = _upload(client, headers, wav, "clip.wav", "audio/wav")
    assert mixed.json()["language_code"] == "te-IN"
    assert "special biryani" in mixed.json()["transcript"]
    _use_llm(client, FakeLlmProvider(turns=["సరే, special biryani."]))
    mixed_chat = _chat(
        client,
        headers,
        mixed.json()["transcript"],
        conversation_id=conversation_id,
        language_code=mixed.json()["language_code"],
    )
    assert mixed_chat.status_code == 200
    restored = client.get(f"/api/genie/conversations/{conversation_id}", headers=headers)
    assert restored.status_code == 200
    assert restored.json()["messages"][0]["content"] == "I want chicken biryani"


def test_llm_timeout_and_mcp_failure_are_safe(client, monkeypatch):
    headers = _register(client, "v5-fail@example.com")
    _use_llm(client, FakeLlmProvider(error=GenieLlmTimeoutError("timeout")))
    timed_out = _chat(client, headers, "I want chicken biryani")
    assert timed_out.status_code == 504

    _use_llm(client, FakeLlmProvider(turns=["Searching."]))

    async def broken(self, *args, **kwargs):
        raise GenieMcpConnectionError("mcp down")

    monkeypatch.setattr(GenieMcpClient, "list_tools", broken)
    failed = _chat(client, headers, "find restaurants")
    assert failed.status_code == 503
    assert client.get("/api/orders", headers=headers).json() == []


def test_empty_name_does_not_invent_a_greeting_name(client):
    headers = _register(client, "v5-anon@example.com")
    llm = FakeLlmProvider(turns=["What would you like to eat?"])
    _use_llm(client, llm)
    response = _chat(client, headers, "Hello")
    assert response.status_code == 200
    instruction = llm.turn_requests[0].system_instruction
    assert "The signed-in user has no saved name. Do not invent a name." in instruction
    assert "Address the signed-in user as" not in instruction


def test_browser_cannot_supply_a_personalization_name(client):
    headers = _register(client, "v5-browser-name@example.com", display_name="Bhanu")
    llm = FakeLlmProvider(turns=["Hello Bhanu."])
    _use_llm(client, llm)
    forged = client.post(
        "/api/genie/chat",
        headers={**headers, "Idempotency-Key": "v5-forged-name"},
        json={"message": "Hi", "display_name": "Rahul"},
    )
    assert forged.status_code == 422
    assert llm.turn_requests == []


def test_one_user_cannot_read_another_users_conversation(client):
    bhanu = _register(client, "v5-owner-bhanu@example.com", display_name="Bhanu")
    rahul = _register(client, "v5-owner-rahul@example.com", display_name="Rahul")
    _use_llm(client, FakeLlmProvider(turns=["Hello Bhanu."]))
    created = _chat(client, bhanu, "Hi")
    conversation_id = created.json()["conversation_id"]
    stolen = client.get(f"/api/genie/conversations/{conversation_id}", headers=rahul)
    assert stolen.status_code == 404
    owned = client.get(f"/api/genie/conversations/{conversation_id}", headers=bhanu)
    assert owned.status_code == 200
    assert "Rahul" not in owned.text


def test_cart_view_quantity_change_and_tracking_use_commerce(client):
    headers = _register(client, "v5-cart@example.com", display_name="Rahul")
    added = client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": DISH_ID, "quantity": 1},
    )
    assert added.status_code == 200, added.text
    _use_llm(client, FakeLlmProvider(turns=["Here is your cart."]))
    viewed = _chat(client, headers, "Show my cart")
    assert viewed.status_code == 200, viewed.text
    assert DISH_NAME in _reply(viewed)
    assert f"₹{DISH_PRICE}" in _reply(viewed)

    _use_llm(
        client,
        FakeLlmProvider(
            turns=[
                (ToolProposal(name="add_to_cart", arguments={"dish_id": DISH_ID, "quantity": 1}),),
                "Updated the quantity.",
            ]
        ),
    )
    conversation_id = viewed.json()["conversation_id"]
    increased = _chat(client, headers, "Make it two.", conversation_id=conversation_id)
    assert increased.status_code == 200, increased.text
    cart = client.get("/api/cart", headers=headers).json()
    assert cart["items"][0]["quantity"] == 2
    assert cart["items"][0]["line_total"] == DISH_PRICE * 2
    assert f"₹{DISH_PRICE * 2}" in _reply(increased)

    _use_llm(client, FakeLlmProvider(turns=[(ToolProposal(name="preview_order", arguments={}),)]))
    preview = _chat(client, headers, "preview my cart", conversation_id=conversation_id)
    placed = _chat(client, headers, "yes", conversation_id=preview.json()["conversation_id"])
    assert placed.json()["state"] == "ordered"
    order_id = client.get("/api/orders", headers=headers).json()[0]["id"]
    _use_llm(
        client,
        FakeLlmProvider(
            turns=[
                (ToolProposal(name="track_order", arguments={"order_id": order_id}),),
                f"Order {order_id} is placed.",
            ]
        ),
    )
    tracked = _chat(client, headers, "Where is my order?", conversation_id=conversation_id)
    assert tracked.status_code == 200, tracked.text
    assert order_id in _reply(tracked)


def test_diet_check_and_2000_reconfirmation_remain_enforced(client):
    veg = _register(
        client,
        "v5-veg@example.com",
        diet="veg",
        city="Hyderabad",
        lat=17.3850,
        lng=78.4867,
    )
    blocked = client.post(
        "/api/cart/items",
        headers=veg,
        json={"dish_id": DISH_ID, "quantity": 1},
    )
    assert blocked.status_code == 409

    headers = _register(client, "v5-2000@example.com", budget=5000)
    added = client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": DISH_ID, "quantity": 8},
    )
    assert added.status_code == 200, added.text
    assert added.json()["total"] > 2000
    _use_llm(client, FakeLlmProvider(turns=[(ToolProposal(name="preview_order", arguments={}),)]))
    preview = _chat(client, headers, "preview my cart")
    assert preview.json()["state"] == "awaiting_reconfirmation"
    conversation_id = preview.json()["conversation_id"]
    first_yes = _chat(client, headers, "yes", conversation_id=conversation_id)
    assert first_yes.json()["state"] == "awaiting_confirmation"
    assert client.get("/api/orders", headers=headers).json() == []
    second_yes = _chat(client, headers, "yes", conversation_id=conversation_id)
    assert second_yes.json()["state"] == "ordered"


def test_chat_retry_reuses_the_same_language_and_idempotency_key(client):
    headers = _register(client, "v5-retry@example.com", display_name="Bhanu")
    llm = FakeLlmProvider(turns=["Would you prefer regular or special?"])
    _use_llm(client, llm)
    first = _chat(
        client,
        headers,
        "I want chicken biryani",
        language_code="en-IN",
        idempotency_key="v5-retry-key",
    )
    second = _chat(
        client,
        headers,
        "I want chicken biryani",
        language_code="en-IN",
        idempotency_key="v5-retry-key",
    )
    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json() == second.json()
    assert len(llm.turn_requests) == 1


def test_question_after_preview_does_not_place_an_order(client):
    headers = _register(client, "v5-question@example.com")
    added = client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": DISH_ID, "quantity": 1},
    )
    assert added.status_code == 200, added.text
    _use_llm(client, FakeLlmProvider(turns=[(ToolProposal(name="preview_order", arguments={}),)]))
    preview = _chat(client, headers, "preview my cart")
    conversation_id = preview.json()["conversation_id"]
    blocker = FakeLlmProvider(turns=["The total is from the preview. Reply yes in English."])
    _use_llm(client, blocker)
    asked = _chat(client, headers, "what is the total?", conversation_id=conversation_id)
    assert asked.status_code == 200
    assert asked.json()["state"] == "awaiting_confirmation"
    assert f"₹{DISH_PRICE}" in _reply(asked)
    assert "Reply yes" in _reply(asked)
    assert blocker.turn_requests == []
    assert client.get("/api/orders", headers=headers).json() == []
    assert client.get("/api/cart", headers=headers).json()["items"]
