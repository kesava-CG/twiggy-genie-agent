"""Regression coverage for unusable Sarvam turns, fallback, and failed-turn recovery."""

import re
from itertools import count

from backend.app.genie.fake_llm import FakeLlmProvider
from backend.app.genie.llm_errors import GenieLlmOutputError
from backend.app.genie.llm_tools import MAX_MODEL_TURNS, ToolProposal
from backend.app.genie.mcp_client import GenieMcpClient

_KEY_COUNTER = count(1)
_UNUSABLE = GenieLlmOutputError("Sarvam returned an unusable response")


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


def _chat(
    client,
    headers,
    message: str,
    *,
    idempotency_key: str | None = None,
    conversation_id: str | None = None,
    language_code: str | None = None,
):
    payload = {"message": message}
    if conversation_id is not None:
        payload["conversation_id"] = conversation_id
    if language_code is not None:
        payload["language_code"] = language_code
    request_headers = dict(headers)
    request_headers["Idempotency-Key"] = idempotency_key or f"recovery-{next(_KEY_COUNTER):04d}"
    return client.post("/api/genie/chat", headers=request_headers, json=payload)


def _use_llm(client, llm: FakeLlmProvider) -> None:
    client.app.state.genie_llm = llm


def _track_tool_calls(monkeypatch) -> list[tuple[str, dict]]:
    executed: list[tuple[str, dict]] = []
    original = GenieMcpClient.call_tool

    async def tracking_call_tool(self, name, arguments=None):
        executed.append((name, dict(arguments or {})))
        return await original(self, name, arguments)

    monkeypatch.setattr(GenieMcpClient, "call_tool", tracking_call_tool)
    return executed


def _reply(response) -> str:
    return response.json()["messages"][-1]["content"]


def _veg_restaurants(client, headers) -> list[dict]:
    response = client.get(
        "/api/restaurants",
        headers=headers,
        params={"city": "Bengaluru", "veg": True},
    )
    assert response.status_code == 200
    restaurants = response.json()
    assert restaurants
    return restaurants


def _menu(client, headers, restaurant_id: str) -> list[dict]:
    response = client.get(f"/api/restaurants/{restaurant_id}/menu", headers=headers)
    assert response.status_code == 200
    dishes = response.json()
    assert dishes
    return dishes


def test_unusable_response_retries_once_and_succeeds(client, monkeypatch):
    headers = _register(client, "recovery-retry@example.com")
    executed = _track_tool_calls(monkeypatch)
    llm = FakeLlmProvider(
        turns=[
            (
                ToolProposal(
                    name="search_restaurants",
                    arguments={"city": "Bengaluru", "veg": True},
                    call_id="search-1",
                ),
            ),
            _UNUSABLE,
            "Please choose a vegetarian restaurant from the results.",
        ]
    )
    _use_llm(client, llm)
    response = _chat(client, headers, "Show vegetarian restaurants")
    assert response.status_code == 200, response.text
    assert "Please choose a vegetarian restaurant" in _reply(response)
    assert len(llm.turn_requests) == 3
    retry = llm.turn_requests[2]
    failed = llm.turn_requests[1]
    assert retry.messages == failed.messages
    assert retry.function_responses == failed.function_responses
    assert retry.function_responses[0].name == "search_restaurants"
    assert executed == [("search_restaurants", {"city": "Bengaluru", "veg": True})]
    assert [message.role for message in client.app.state.genie_store.snapshot(
        response.json()["conversation_id"]
    ).messages] == ["user", "assistant"]


def test_two_unusable_responses_do_not_retry_again(client, monkeypatch):
    headers = _register(client, "recovery-twice@example.com")
    executed = _track_tool_calls(monkeypatch)
    llm = FakeLlmProvider(turns=[_UNUSABLE, _UNUSABLE, "This reply must not be used."])
    _use_llm(client, llm)
    response = _chat(client, headers, "Find dosa")
    assert response.status_code == 502
    assert response.json()["detail"] == "Genie returned an unusable response"
    assert len(llm.turn_requests) == 2
    assert llm.turns == ["This reply must not be used."]
    assert executed == []


def test_invalid_proposals_execute_no_tools(client, monkeypatch):
    headers = _register(client, "recovery-invalid@example.com")
    executed = _track_tool_calls(monkeypatch)
    llm = FakeLlmProvider(
        turns=[
            (
                ToolProposal(
                    name="search_restaurants",
                    arguments={"city": 12},
                    call_id="bad-search",
                ),
            )
        ]
    )
    _use_llm(client, llm)
    response = _chat(client, headers, "search with a bad city")
    assert response.status_code == 502
    assert executed == []
    assert len(llm.turn_requests) == 1
    assert client.get("/api/cart", headers=headers).json()["items"] == []


def test_repeated_read_only_proposal_executes_once(client, monkeypatch):
    headers = _register(client, "recovery-repeat@example.com")
    executed = _track_tool_calls(monkeypatch)
    search = {"city": "Bengaluru", "veg": True}
    llm = FakeLlmProvider(
        turns=[
            (ToolProposal(name="search_restaurants", arguments=search, call_id="s1"),),
            (ToolProposal(name="search_restaurants", arguments=search, call_id="s2"),),
            "The same vegetarian search is already available.",
        ]
    )
    _use_llm(client, llm)
    response = _chat(client, headers, "search vegetarian restaurants twice")
    assert response.status_code == 200, response.text
    assert executed == [("search_restaurants", search)]
    assert llm.turn_requests[2].function_responses[0].call_id == "s2"


def test_four_read_only_turns_return_a_grounded_fallback(client, monkeypatch):
    headers = _register(client, "recovery-fallback@example.com")
    executed = _track_tool_calls(monkeypatch)
    restaurants = _veg_restaurants(client, headers)
    chosen = restaurants[:3]
    menus = {item["id"]: _menu(client, headers, item["id"]) for item in chosen}
    llm = FakeLlmProvider(
        turns=[
            (
                ToolProposal(
                    name="search_restaurants",
                    arguments={"city": "Bengaluru", "veg": True},
                    call_id="search",
                ),
            ),
            *[
                (
                    ToolProposal(
                        name="get_menu",
                        arguments={"restaurant_id": item["id"]},
                        call_id=f"menu-{index}",
                    ),
                )
                for index, item in enumerate(chosen)
            ],
            "This fifth model turn must not run.",
        ]
    )
    _use_llm(client, llm)
    response = _chat(client, headers, "Okay then, order a veg biryani for me.")
    assert response.status_code == 200, response.text
    assert len(llm.turn_requests) == MAX_MODEL_TURNS
    reply = _reply(response)
    known_dishes = [dish for menu in menus.values() for dish in menu]
    quoted = [dish for dish in known_dishes if dish["name"] in reply and dish["id"] in reply]
    for dish in quoted:
        assert "biryani" in dish["name"].lower()
        assert f"₹{dish['price']}" in reply
        restaurant = next(item for item in chosen if item["id"] == dish["restaurant_id"])
        assert restaurant["name"] in reply or dish["restaurant_id"] in reply
    assert "Invented Palace" not in reply
    quoted_prices = {int(amount) for amount in re.findall(r"₹(\d+)", reply)}
    if quoted:
        assert quoted_prices
        assert quoted_prices <= {dish["price"] for dish in known_dishes}
    else:
        assert "not available" in reply.lower() or "అందుబాటులో లేదు" in reply
    assert "added" not in reply.lower()
    assert "placed" not in reply.lower()
    assert "Gulab Jamun" not in reply
    assert "Chocolate Brownie" not in reply
    assert [name for name, _arguments in executed] == [
        "search_restaurants",
        "get_menu",
        "get_menu",
        "get_menu",
    ]
    assert client.get("/api/cart", headers=headers).json()["items"] == []
    assert client.get("/api/orders", headers=headers).json() == []


def test_fallback_does_not_invent_catalogue_facts(client, monkeypatch):
    headers = _register(client, "recovery-facts@example.com")
    executed = _track_tool_calls(monkeypatch)
    restaurants = _veg_restaurants(client, headers)
    restaurant = restaurants[0]
    dishes = _menu(client, headers, restaurant["id"])
    llm = FakeLlmProvider(
        turns=[
            (
                ToolProposal(
                    name="get_menu",
                    arguments={"restaurant_id": restaurant["id"]},
                    call_id="menu",
                ),
            ),
            (
                ToolProposal(
                    name="get_menu",
                    arguments={"restaurant_id": restaurant["id"]},
                    call_id="menu-again",
                ),
            ),
            (
                ToolProposal(
                    name="get_menu",
                    arguments={"restaurant_id": restaurant["id"]},
                    call_id="menu-third",
                ),
            ),
            (
                ToolProposal(
                    name="get_menu",
                    arguments={"restaurant_id": restaurant["id"]},
                    call_id="menu-fourth",
                ),
            ),
        ]
    )
    _use_llm(client, llm)
    response = _chat(client, headers, "show that menu")
    assert response.status_code == 200, response.text
    assert len(llm.turn_requests) == MAX_MODEL_TURNS
    assert executed == [("get_menu", {"restaurant_id": restaurant["id"]})]
    reply = _reply(response)
    assert any(dish["name"] in reply and f"₹{dish['price']}" in reply for dish in dishes)
    assert "Hyderabadi Chicken Biryani" not in reply
    assert "Tiffin Express 76" not in reply
    for token in reply.replace("₹", " ").replace("(", " ").replace(")", " ").split():
        if token.startswith("D") and token[1:].isdigit():
            assert token in {dish["id"] for dish in dishes}
        if token.startswith("R") and token[1:].isdigit():
            assert token == restaurant["id"]


def test_failed_turn_idempotency_and_later_recovery(client):
    headers = _register(client, "recovery-history@example.com")
    started = FakeLlmProvider(turns=["What would you like to eat?"])
    _use_llm(client, started)
    first = _chat(client, headers, "Hello", idempotency_key="history-hello")
    assert first.status_code == 200, first.text
    conversation_id = first.json()["conversation_id"]

    failed_llm = FakeLlmProvider(turns=[_UNUSABLE, _UNUSABLE])
    _use_llm(client, failed_llm)
    failed = _chat(
        client,
        headers,
        "సరే అయితే నాకు veg biryani order చేయవా?",
        idempotency_key="failed-telugu-1",
        conversation_id=conversation_id,
        language_code="te-IN",
    )
    assert failed.status_code == 502
    stored = client.app.state.genie_store.snapshot(conversation_id)
    assert [message.role for message in stored.messages] == ["user", "assistant", "user"]

    retry_llm = FakeLlmProvider(turns=["Please choose a vegetarian option."])
    _use_llm(client, retry_llm)
    retried = _chat(
        client,
        headers,
        "సరే అయితే నాకు veg biryani order చేయవా?",
        idempotency_key="failed-telugu-1",
        conversation_id=conversation_id,
        language_code="te-IN",
    )
    assert retried.status_code == 200, retried.text
    stored = client.app.state.genie_store.snapshot(conversation_id)
    assert [message.role for message in stored.messages] == [
        "user",
        "assistant",
        "user",
        "assistant",
    ]

    second_fail = FakeLlmProvider(turns=[_UNUSABLE, _UNUSABLE])
    _use_llm(client, second_fail)
    failed_again = _chat(
        client,
        headers,
        "failed veg order request",
        idempotency_key="failed-english-2",
        conversation_id=conversation_id,
        language_code="en-IN",
    )
    assert failed_again.status_code == 502

    success_llm = FakeLlmProvider(turns=["Please choose a vegetarian dish. Nothing was ordered."])
    _use_llm(client, success_llm)
    recovered = _chat(
        client,
        headers,
        "Okay then, order a veg biryani for me.",
        idempotency_key="recovery-english-3",
        conversation_id=conversation_id,
        language_code="en-IN",
    )
    assert recovered.status_code == 200, recovered.text
    reply = _reply(recovered)
    assert "placed" not in reply.lower()
    assert "added" not in reply.lower()
    assert "Gulab Jamun" not in reply
    assert "not available" in reply.lower() or "Nothing was ordered." in reply
    model_text = " ".join(message.content for message in success_llm.turn_requests[0].messages)
    assert "Okay then, order a veg biryani for me." in model_text
    assert "failed veg order request" not in model_text
    history = client.get(f"/api/genie/conversations/{conversation_id}", headers=headers)
    assert history.status_code == 200
    contents = [message["content"] for message in history.json()["messages"]]
    assert "failed veg order request" in contents
    assert "సరే అయితే నాకు veg biryani order చేయవా?" in contents
    assert client.get("/api/cart", headers=headers).json()["items"] == []
    assert client.get("/api/orders", headers=headers).json() == []
