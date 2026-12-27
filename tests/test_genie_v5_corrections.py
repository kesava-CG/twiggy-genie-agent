"""V5 correction coverage for confirmation, language, names and grounding."""

from itertools import count

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.genie.fake_llm import FakeLlmProvider
from backend.app.genie.grounding import UNAVAILABLE_REPLY, UNGROUNDED_REPLY
from backend.app.genie.language import (
    reply_speech_language,
    resolve_turn_language,
    restore_display_name,
)
from backend.app.genie.llm_tools import MAX_MODEL_TURNS, ToolProposal
from backend.app.genie.mcp_client import GenieMcpClient
from backend.app.genie.ordering import (
    ambiguous_confirmation_reply,
    declined_reply,
    is_ambiguous_acknowledgement,
)
from backend.app.genie.speech import SPEAKER_EN, SPEAKER_TE, SpeechAudio
from backend.app.models import GenieToolJournalEntry
from tests.test_genie_voice import _FakeSpeech, _speak, _wav_bytes

_KEY_COUNTER = count(1)
DISH_ID = "D1889"
DISH_NAME = "Hyderabadi Chicken Biryani (Special)"
DISH_PRICE = 286
RESTAURANT_ID = "R076"
RESTAURANT_NAME = "Tiffin Express 76"
AMBIGUOUS_REPLIES = (
    "ok",
    "ok thanks",
    "thanks",
    "sounds good",
    "alright",
    "maybe",
)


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


def _login(client, email: str):
    response = client.post(
        "/api/auth/login",
        json={"email": email, "password": "correct-horse"},
    )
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
    request_headers["Idempotency-Key"] = idempotency_key or f"v5c-key-{next(_KEY_COUNTER):04d}"
    return client.post("/api/genie/chat", headers=request_headers, json=payload)


def _use_llm(client, llm: FakeLlmProvider) -> None:
    client.app.state.genie_llm = llm


def _reply(response) -> str:
    return response.json()["messages"][-1]["content"]


def _preview(client, headers, conversation_id: str | None = None):
    _use_llm(client, FakeLlmProvider(turns=[(ToolProposal(name="preview_order", arguments={}),)]))
    preview = _chat(client, headers, "preview my cart", conversation_id=conversation_id)
    assert preview.status_code == 200, preview.text
    return preview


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


def test_language_and_name_helpers_stay_on_the_current_turn():
    assert resolve_turn_language("I want chicken biryani.") == "en-IN"
    assert resolve_turn_language("I want chicken biryani.", "te-IN") == "en-IN"
    assert resolve_turn_language("నాకు special biryani కావాలి", "en-IN") == "te-IN"
    assert resolve_turn_language("Show my cart.", None) == "en-IN"
    assert reply_speech_language("Would you prefer special?", "te-IN") == "en-IN"
    assert reply_speech_language("ఎన్ని పోర్షన్లు కావాలి?", "en-IN") == "te-IN"
    assert restore_display_name("బాను, మీకు biryani కావాలి.", "Bhanu").startswith("Bhanu")
    assert restore_display_name("Hello bhanu.", "Bhanu") == "Hello Bhanu."
    assert "Rahul" not in restore_display_name("Hello Bhanu.", "Bhanu")
    assert is_ambiguous_acknowledgement("ok thanks")
    assert is_ambiguous_acknowledgement("OK, thanks!")
    assert not is_ambiguous_acknowledgement("yes")
    assert not is_ambiguous_acknowledgement("no")
    assert MAX_MODEL_TURNS == 4


def test_ambiguous_acknowledgements_leave_cart_and_confirmation_unchanged(client):
    headers = _register(client, "v5c-ambiguous@example.com", display_name="Bhanu")
    added = client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": DISH_ID, "quantity": 1},
    )
    assert added.status_code == 200, added.text
    preview = _preview(client, headers)
    conversation_id = preview.json()["conversation_id"]
    assert preview.json()["state"] == "awaiting_confirmation"
    before = client.get("/api/cart", headers=headers).json()

    for index, phrase in enumerate(AMBIGUOUS_REPLIES):
        blocker = FakeLlmProvider(
            turns=[
                (ToolProposal(name="add_to_cart", arguments={"dish_id": DISH_ID, "quantity": 1}),),
                "Added another portion.",
            ]
        )
        _use_llm(client, blocker)
        response = _chat(client, headers, phrase, conversation_id=conversation_id)
        assert response.status_code == 200, response.text
        assert response.json()["state"] == "awaiting_confirmation"
        assert _reply(response) == ambiguous_confirmation_reply()
        assert blocker.turn_requests == []
        cart = client.get("/api/cart", headers=headers).json()
        assert cart["items"] == before["items"]
        assert cart["total"] == before["total"] == DISH_PRICE
        assert client.get("/api/orders", headers=headers).json() == []
        assert index >= 0

    declined = _chat(client, headers, "no", conversation_id=conversation_id)
    assert declined.status_code == 200
    assert _reply(declined) == declined_reply()
    assert declined.json()["state"] == "collecting"
    assert client.get("/api/orders", headers=headers).json() == []
    assert client.get("/api/cart", headers=headers).json()["total"] == DISH_PRICE


def test_exact_yes_places_once_after_ambiguous_reply_and_duplicate_submit(client):
    headers = _register(client, "v5c-yes@example.com", display_name="Rahul")
    added = client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": DISH_ID, "quantity": 1},
    )
    assert added.status_code == 200, added.text
    preview = _preview(client, headers)
    conversation_id = preview.json()["conversation_id"]
    _use_llm(client, FakeLlmProvider(turns=["should not run"]))
    ambiguous = _chat(client, headers, "ok thanks", conversation_id=conversation_id)
    assert ambiguous.json()["state"] == "awaiting_confirmation"

    placed = _chat(
        client,
        headers,
        "yes",
        conversation_id=conversation_id,
        idempotency_key="v5c-place-once",
    )
    assert placed.status_code == 200, placed.text
    assert placed.json()["state"] == "ordered"
    orders = client.get("/api/orders", headers=headers).json()
    assert len(orders) == 1

    duplicate = _chat(
        client,
        headers,
        "yes",
        conversation_id=conversation_id,
        idempotency_key="v5c-place-once",
    )
    assert duplicate.status_code == 200
    assert duplicate.json() == placed.json()
    assert len(client.get("/api/orders", headers=headers).json()) == 1

    repeated = _chat(client, headers, "yes", conversation_id=conversation_id)
    assert repeated.status_code == 200
    assert len(client.get("/api/orders", headers=headers).json()) == 1
    assert client.get("/api/cart", headers=headers).json()["items"] == []


def test_ambiguous_reply_does_not_bypass_budget_or_2000_reconfirmation(client):
    budgeted = _register(client, "v5c-budget@example.com", budget=200)
    client.post("/api/cart/items", headers=budgeted, json={"dish_id": DISH_ID, "quantity": 1})
    preview = _preview(client, budgeted)
    assert preview.json()["state"] == "awaiting_reconfirmation"
    conversation_id = preview.json()["conversation_id"]
    blocker = FakeLlmProvider(turns=["should not run"])
    _use_llm(client, blocker)
    ambiguous = _chat(client, budgeted, "sounds good", conversation_id=conversation_id)
    assert ambiguous.json()["state"] == "awaiting_reconfirmation"
    assert _reply(ambiguous) == ambiguous_confirmation_reply(reconfirm=True)
    assert blocker.turn_requests == []
    assert client.get("/api/orders", headers=budgeted).json() == []
    first_yes = _chat(client, budgeted, "yes", conversation_id=conversation_id)
    assert first_yes.json()["state"] == "awaiting_confirmation"
    second_yes = _chat(client, budgeted, "yes", conversation_id=conversation_id)
    assert second_yes.json()["state"] == "ordered"

    high = _register(client, "v5c-2000@example.com", budget=5000)
    added = client.post(
        "/api/cart/items",
        headers=high,
        json={"dish_id": DISH_ID, "quantity": 8},
    )
    assert added.status_code == 200, added.text
    assert added.json()["total"] > 2000
    preview = _preview(client, high)
    assert preview.json()["state"] == "awaiting_reconfirmation"
    conversation_id = preview.json()["conversation_id"]
    maybe = _chat(client, high, "maybe", conversation_id=conversation_id)
    assert maybe.json()["state"] == "awaiting_reconfirmation"
    assert client.get("/api/orders", headers=high).json() == []
    assert client.get("/api/cart", headers=high).json()["items"][0]["quantity"] == 8


def test_two_users_keep_language_names_and_speech_isolated(client):
    bhanu = _register(client, "v5c-bhanu@example.com", display_name="Bhanu")
    rahul = _register(client, "v5c-rahul@example.com", display_name="Rahul")
    speech = _install_speech(client)

    bhanu_welcome = client.post("/api/genie/voice/welcome", headers=bhanu)
    rahul_welcome = client.post("/api/genie/voice/welcome", headers=rahul)
    assert bhanu_welcome.json()["greeting"].startswith("Hello Bhanu!")
    assert rahul_welcome.json()["greeting"].startswith("Hello Rahul!")
    assert "Rahul" not in bhanu_welcome.json()["greeting"]
    assert "Bhanu" not in rahul_welcome.json()["greeting"]
    assert "Bhanu" in speech.speak_calls[0]["text"]
    assert "Rahul" in speech.speak_calls[1]["text"]

    bhanu_llm = FakeLlmProvider(turns=["Hello బాను, what would you like to eat?"])
    _use_llm(client, bhanu_llm)
    bhanu_chat = _chat(client, bhanu, "Hi", language_code="en-IN")
    assert bhanu_chat.status_code == 200
    assert "English" in bhanu_llm.turn_requests[0].system_instruction
    assert "Bhanu" in _reply(bhanu_chat)
    assert "బాను" not in _reply(bhanu_chat)
    assert "Rahul" not in _reply(bhanu_chat)
    bhanu_id = bhanu_chat.json()["conversation_id"]
    spoken = _speak(client, bhanu, bhanu_id, "te-IN")
    assert spoken.status_code == 200
    assert speech.speak_calls[-1]["text"] == _reply(bhanu_chat)
    assert "Bhanu" in speech.speak_calls[-1]["text"]
    assert speech.speak_calls[-1]["language_code"] == "en-IN"
    assert speech.speak_calls[-1]["speaker"] == SPEAKER_EN

    telugu_llm = FakeLlmProvider(turns=["బాను, ఎన్ని పోర్షన్లు కావాలి?"])
    _use_llm(client, telugu_llm)
    telugu = _chat(
        client,
        bhanu,
        "స్పెషల్ చికెన్ బిర్యానీ",
        conversation_id=bhanu_id,
        language_code="te-IN",
    )
    assert telugu.status_code == 200
    assert "Telugu" in telugu_llm.turn_requests[0].system_instruction
    assert "Bhanu" in _reply(telugu)
    spoken_te = _speak(client, bhanu, bhanu_id, "en-IN")
    assert spoken_te.status_code == 200
    assert speech.speak_calls[-1]["language_code"] == "te-IN"
    assert speech.speak_calls[-1]["speaker"] == SPEAKER_TE
    assert "Bhanu" in speech.speak_calls[-1]["text"]

    english_llm = FakeLlmProvider(turns=["How many portions would you like?"])
    _use_llm(client, english_llm)
    english = _chat(
        client,
        bhanu,
        "Just one portion.",
        conversation_id=bhanu_id,
    )
    assert english.status_code == 200
    assert "English" in english_llm.turn_requests[0].system_instruction
    assert "Telugu or Telugu-English" not in english_llm.turn_requests[0].system_instruction

    mixed_llm = FakeLlmProvider(turns=["సరే, special biryani."])
    _use_llm(client, mixed_llm)
    mixed = _chat(
        client,
        bhanu,
        "నాకు special biryani కావాలి",
        conversation_id=bhanu_id,
        language_code="te-IN",
    )
    assert mixed.status_code == 200
    assert "Telugu" in mixed_llm.turn_requests[0].system_instruction

    rahul_llm = FakeLlmProvider(turns=["Hello రాహుల్, what would you like to eat?"])
    _use_llm(client, rahul_llm)
    rahul_chat = _chat(client, rahul, "Hi", language_code="en-IN")
    assert "Rahul" in _reply(rahul_chat)
    assert "Bhanu" not in _reply(rahul_chat)
    rahul_id = rahul_chat.json()["conversation_id"]
    stolen = client.get(f"/api/genie/conversations/{bhanu_id}", headers=rahul)
    assert stolen.status_code == 404
    stolen_speak = _speak(client, rahul, bhanu_id, "en-IN")
    assert stolen_speak.status_code == 404

    bhanu_again = _login(client, "v5c-bhanu@example.com")
    restored = client.get(f"/api/genie/conversations/{bhanu_id}", headers=bhanu_again)
    assert restored.status_code == 200
    assert "Rahul" not in restored.text
    welcome_again = client.post("/api/genie/voice/welcome", headers=bhanu_again)
    assert welcome_again.json()["greeting"].startswith("Hello Bhanu!")
    rahul_again = _login(client, "v5c-rahul@example.com")
    rahul_welcome_again = client.post("/api/genie/voice/welcome", headers=rahul_again)
    assert rahul_welcome_again.json()["greeting"].startswith("Hello Rahul!")
    owned = client.get(f"/api/genie/conversations/{rahul_id}", headers=rahul_again)
    assert owned.status_code == 200
    assert "Bhanu" not in owned.text


def test_discovery_prices_and_unavailable_dishes_stay_grounded(client):
    headers = _register(client, "v5c-ground@example.com", display_name="Bhanu")
    grounded = FakeLlmProvider(
        turns=[
            (
                ToolProposal(
                    name="search_restaurants",
                    arguments={"city": "Hyderabad", "cuisine": "Biryani", "min_rating": 4.5},
                ),
            ),
            (ToolProposal(name="get_menu", arguments={"restaurant_id": RESTAURANT_ID}),),
            (
                f"{RESTAURANT_NAME} has {DISH_NAME} ({DISH_ID}) for ₹{DISH_PRICE}."
            ),
        ]
    )
    _use_llm(client, grounded)
    found = _chat(client, headers, "Find chicken biryani in Hyderabad.")
    assert found.status_code == 200, found.text
    assert RESTAURANT_NAME in _reply(found)
    assert DISH_NAME in _reply(found)
    assert f"₹{DISH_PRICE}" in _reply(found)

    invented = FakeLlmProvider(
        turns=[
            (ToolProposal(name="get_menu", arguments={"restaurant_id": RESTAURANT_ID}),),
            f"{RESTAURANT_NAME} has {DISH_NAME} for ₹999.",
        ]
    )
    _use_llm(client, invented)
    fake_price = _chat(
        client,
        headers,
        "What does special biryani cost?",
        conversation_id=found.json()["conversation_id"],
    )
    assert fake_price.status_code == 200
    assert "₹999" not in _reply(fake_price)
    assert DISH_NAME in _reply(fake_price) or RESTAURANT_ID in _reply(fake_price)
    assert f"₹{DISH_PRICE}" in _reply(fake_price)

    missing = FakeLlmProvider(
        turns=[
            (
                ToolProposal(
                    name="search_restaurants",
                    arguments={"city": "Bengaluru", "cuisine": "Biryani"},
                ),
            ),
            "Chicken biryani is available at Tiffin Express 76 for ₹286.",
        ]
    )
    _use_llm(client, missing)
    unavailable = _chat(client, headers, "Find chicken biryani in Bengaluru.")
    assert unavailable.status_code == 200, unavailable.text
    reply = _reply(unavailable)
    assert "₹286" not in reply
    assert reply in {UNAVAILABLE_REPLY, UNGROUNDED_REPLY} or "not available" in reply.lower()
    assert client.get("/api/cart", headers=headers).json()["items"] == []


def _journal_rows(engine, user_id: str) -> list[tuple[str, str, str]]:
    with Session(engine) as session:
        rows = session.scalars(
            select(GenieToolJournalEntry).where(GenieToolJournalEntry.user_id == user_id)
        ).all()
        return sorted((row.tool_name, row.status, row.idempotency_key) for row in rows)


def test_pending_confirmation_blocks_questions_and_unrelated_messages(client, engine, monkeypatch):
    headers = _register(client, "v5c-pending@example.com", display_name="Bhanu")
    added = client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": DISH_ID, "quantity": 1},
    )
    assert added.status_code == 200, added.text
    preview = _preview(client, headers)
    conversation_id = preview.json()["conversation_id"]
    before_cart = client.get("/api/cart", headers=headers).json()
    stored = client.app.state.genie_store.snapshot(conversation_id)
    assert stored is not None
    confirmation_id = stored.confirmation_id
    user_id = client.get("/api/profile", headers=headers).json()["user_id"]
    journal_before = _journal_rows(engine, user_id)
    executed: list[str] = []
    original = GenieMcpClient.call_tool

    async def tracking(self, name, arguments=None):
        executed.append(name)
        return await original(self, name, arguments)

    monkeypatch.setattr(GenieMcpClient, "call_tool", tracking)

    phrases = (
        "ok",
        "ok thanks",
        "thanks",
        "maybe",
        "sounds good",
        "alright",
        "what is the total?",
        "Add another portion of biryani.",
    )
    for phrase in phrases:
        blocker = FakeLlmProvider(
            turns=[
                (ToolProposal(name="add_to_cart", arguments={"dish_id": DISH_ID, "quantity": 1}),),
                "Added another portion.",
            ]
        )
        _use_llm(client, blocker)
        response = _chat(client, headers, phrase, conversation_id=conversation_id)
        assert response.status_code == 200, response.text
        assert response.json()["state"] == "awaiting_confirmation"
        assert "Reply yes" in _reply(response)
        assert blocker.turn_requests == []
        if phrase == "what is the total?":
            assert f"₹{DISH_PRICE}" in _reply(response)
            assert DISH_NAME in _reply(response)
            assert RESTAURANT_NAME in _reply(response)
        cart = client.get("/api/cart", headers=headers).json()
        assert cart["items"] == before_cart["items"]
        assert cart["total"] == before_cart["total"] == DISH_PRICE
        assert client.get("/api/orders", headers=headers).json() == []
        current = client.app.state.genie_store.snapshot(conversation_id)
        assert current is not None
        assert current.confirmation_id == confirmation_id
        assert current.state == "awaiting_confirmation"
        assert _journal_rows(engine, user_id) == journal_before

    assert executed == []
    placed = _chat(client, headers, "yes", conversation_id=conversation_id)
    assert placed.status_code == 200, placed.text
    assert placed.json()["state"] == "ordered"
    assert len(client.get("/api/orders", headers=headers).json()) == 1


def test_model_cannot_invent_restaurant_dish_price_or_availability(client):
    headers = _register(client, "v5c-invent@example.com", display_name="Rahul")
    invented_restaurant = FakeLlmProvider(
        turns=[
            (
                ToolProposal(
                    name="search_restaurants",
                    arguments={"city": "Hyderabad", "cuisine": "Biryani", "min_rating": 4.5},
                ),
            ),
            "Paradise Palace is open and has chicken biryani.",
        ]
    )
    _use_llm(client, invented_restaurant)
    restaurant = _chat(client, headers, "Find a biryani restaurant.")
    assert restaurant.status_code == 200, restaurant.text
    assert "Paradise Palace" not in _reply(restaurant)

    invented_dish = FakeLlmProvider(
        turns=[
            (ToolProposal(name="get_menu", arguments={"restaurant_id": RESTAURANT_ID}),),
            f"{RESTAURANT_NAME} has Dragon Fire Noodles for ₹286.",
        ]
    )
    _use_llm(client, invented_dish)
    dish = _chat(
        client,
        headers,
        "What can I order there?",
        conversation_id=restaurant.json()["conversation_id"],
    )
    assert dish.status_code == 200, dish.text
    assert "Dragon Fire Noodles" not in _reply(dish)
    assert RESTAURANT_ID in _reply(dish) or DISH_NAME in _reply(dish)

    invented_price = FakeLlmProvider(
        turns=[
            (ToolProposal(name="get_menu", arguments={"restaurant_id": RESTAURANT_ID}),),
            f"{RESTAURANT_NAME} has {DISH_NAME} ({DISH_ID}) for ₹999.",
        ]
    )
    _use_llm(client, invented_price)
    price = _chat(
        client,
        headers,
        "How much is the special biryani?",
        conversation_id=restaurant.json()["conversation_id"],
    )
    assert price.status_code == 200, price.text
    assert "₹999" not in _reply(price)
    assert f"₹{DISH_PRICE}" in _reply(price)

    unrelated = FakeLlmProvider(
        turns=[
            (ToolProposal(name="get_menu", arguments={"restaurant_id": RESTAURANT_ID}),),
            f"{DISH_NAME} ({DISH_ID}) is available at Chaat Hub 1 (R001) for ₹{DISH_PRICE}.",
        ]
    )
    _use_llm(client, unrelated)
    availability = _chat(
        client,
        headers,
        "Is that biryani available at Chaat Hub 1?",
        conversation_id=restaurant.json()["conversation_id"],
    )
    assert availability.status_code == 200, availability.text
    reply = _reply(availability)
    assert "Chaat Hub 1" not in reply
    assert "R001" not in reply
    assert DISH_NAME in reply
    assert RESTAURANT_ID in reply or RESTAURANT_NAME in reply
    assert "biryani is not available in the current catalogue in Hyderabad" not in reply.lower()
    assert "Bengaluru" in reply
    assert "Hyderabad" in reply
    assert client.get("/api/cart", headers=headers).json()["items"] == []
    assert client.get("/api/orders", headers=headers).json() == []


def test_out_of_city_restaurant_keeps_established_hyderabad_dish(client):
    headers = _register(client, "v5c-city-mismatch@example.com", display_name="Rahul")
    established = FakeLlmProvider(
        turns=[
            (
                ToolProposal(
                    name="search_restaurants",
                    arguments={"city": "Hyderabad", "cuisine": "Biryani", "min_rating": 4.5},
                ),
            ),
            (ToolProposal(name="get_menu", arguments={"restaurant_id": RESTAURANT_ID}),),
            f"{RESTAURANT_NAME} has {DISH_NAME} ({DISH_ID}) for ₹{DISH_PRICE}.",
        ]
    )
    _use_llm(client, established)
    found = _chat(client, headers, "Find chicken biryani in Hyderabad.")
    assert found.status_code == 200, found.text
    conversation_id = found.json()["conversation_id"]
    assert DISH_NAME in _reply(found)

    unrelated = FakeLlmProvider(
        turns=[
            (ToolProposal(name="get_menu", arguments={"restaurant_id": RESTAURANT_ID}),),
            f"{DISH_NAME} ({DISH_ID}) is available at Chaat Hub 1 (R001) for ₹{DISH_PRICE}.",
        ]
    )
    _use_llm(client, unrelated)
    availability = _chat(
        client,
        headers,
        "Is that biryani available at Chaat Hub 1?",
        conversation_id=conversation_id,
    )
    assert availability.status_code == 200, availability.text
    reply = _reply(availability)
    assert DISH_NAME in reply
    assert DISH_ID in reply
    assert RESTAURANT_ID in reply or RESTAURANT_NAME in reply
    assert "biryani is not available in the current catalogue in Hyderabad" not in reply.lower()
    assert "Chaat Hub 1" not in reply
    assert "R001" not in reply
    assert "That restaurant is in Bengaluru, not Hyderabad." in reply
    assert "D0001" not in reply
    assert "D0002" not in reply
    assert "Mysore Masala Dosa" not in reply
    assert client.get("/api/cart", headers=headers).json()["items"] == []
    assert client.get("/api/orders", headers=headers).json() == []


def test_hyderabad_chaat_request_still_matches_chaat_dishes(client):
    headers = _register(client, "v5c-chaat@example.com")
    _use_llm(
        client,
        FakeLlmProvider(
            turns=[
                (ToolProposal(name="get_menu", arguments={"restaurant_id": "R046"}),),
                "Gulab Jamun is the best chaat.",
            ]
        ),
    )
    response = _chat(client, headers, "Please order Sprouts Chaat.")
    assert response.status_code == 200, response.text
    reply = _reply(response)
    assert "Sprouts Chaat" in reply
    assert "Gulab Jamun" not in reply
    assert "not available in the current catalogue in Hyderabad" not in reply.lower()


def test_model_turn_limit_applies_to_one_user_message_only(client):
    headers = _register(client, "v5c-turns@example.com")
    first = FakeLlmProvider(turns=["What would you like to eat?"])
    _use_llm(client, first)
    started = _chat(client, headers, "Hello")
    conversation_id = started.json()["conversation_id"]
    for index in range(5):
        llm = FakeLlmProvider(turns=[f"Turn {index} is ready."])
        _use_llm(client, llm)
        response = _chat(
            client,
            headers,
            f"Continue {index}",
            conversation_id=conversation_id,
        )
        assert response.status_code == 200, response.text
        assert f"Turn {index} is ready." in _reply(response)
        assert len(llm.turn_requests) == 1

    looping = FakeLlmProvider(
        turns=[
            (ToolProposal(name="view_cart", arguments={}, call_id=f"c{index}"),)
            for index in range(5)
        ]
    )
    _use_llm(client, looping)
    blocked = _chat(client, headers, "keep checking the cart", conversation_id=conversation_id)
    assert blocked.status_code == 502
    assert len(looping.turn_requests) == MAX_MODEL_TURNS
