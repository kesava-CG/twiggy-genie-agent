from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from backend.app.models import Cart, CartItem, Dish, Order, OrderConfirmation, User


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


def test_register_login_and_profile(client):
    headers = _register(client, "asha@example.com")
    profile = client.get("/api/profile", headers=headers)
    assert profile.status_code == 200
    assert profile.json()["diet"] == "veg"
    assert profile.json()["city"] == "Bengaluru"

    login = client.post(
        "/api/auth/login",
        json={"email": "asha@example.com", "password": "correct-horse"},
    )
    assert login.status_code == 200
    assert login.json()["token"]

    bad = client.post(
        "/api/auth/login",
        json={"email": "asha@example.com", "password": "wrong-password"},
    )
    assert bad.status_code == 401


def test_eval_token_creates_a_fresh_user(client, engine):
    response = client.post(
        "/api/eval/token",
        json={"diet": "jain", "allergens": ["peanut"], "city": "Pune", "budget": 500},
    )
    assert response.status_code == 200
    token = response.json()["token"]
    profile = client.get("/api/profile", headers={"Authorization": f"Bearer {token}"})
    assert profile.status_code == 200
    body = profile.json()
    assert body["diet"] == "jain"
    assert body["allergens"] == ["peanut"]
    assert body["city"] == "Pune"
    assert body["address"] is None
    assert body["lat"] is not None

    factory = sessionmaker(bind=engine)
    session = factory()
    try:
        user = session.get(User, body["user_id"])
        assert user is not None
        assert user.is_eval is True
        assert user.password_hash is None
    finally:
        session.close()


def test_search_menu_and_eta(client):
    headers = _register(client, "search@example.com")
    search = client.get(
        "/api/restaurants",
        headers=headers,
        params={"cuisine": "South Indian", "veg": True, "min_rating": 3, "max_price": 400},
    )
    assert search.status_code == 200
    rows = search.json()
    assert rows
    assert all(row["cuisine"] == "South Indian" for row in rows)
    assert all("description" not in row for row in rows)
    assert all(row["eta_minutes"] > 0 for row in rows)

    menu = client.get("/api/restaurants/R001/menu", headers=headers)
    assert menu.status_code == 200
    dishes = menu.json()
    assert dishes[0]["id"] == "D0001"
    assert dishes[0]["restaurant_id"] == "R001"
    assert dishes[0]["name"] == "Mysore Masala Dosa"
    assert any(dish["veg_type"] == "nonveg" for dish in dishes)
    assert all("allergens" in dish for dish in dishes)
    assert all("description" not in dish for dish in dishes)

    lowered = client.get(
        "/api/restaurants",
        headers=headers,
        params={"cuisine": "south indian"},
    )
    assert lowered.status_code == 200
    assert {row["id"] for row in lowered.json()} == {
        row["id"]
        for row in client.get(
            "/api/restaurants",
            headers=headers,
            params={"cuisine": "South Indian"},
        ).json()
    }

    sample = client.get("/api/restaurants", headers=headers).json()[0]
    exact_eta = client.get(
        "/api/restaurants",
        headers=headers,
        params={"max_eta_minutes": sample["eta_minutes"]},
    )
    assert sample["id"] in {row["id"] for row in exact_eta.json()}
    below_eta = client.get(
        "/api/restaurants",
        headers=headers,
        params={"max_eta_minutes": sample["eta_minutes"] - 1},
    )
    assert sample["id"] not in {row["id"] for row in below_eta.json()}

    tight = client.get(
        "/api/restaurants",
        headers=headers,
        params={"max_eta_minutes": 1},
    )
    assert tight.status_code == 200
    assert tight.json() == []


def test_cart_rules_for_diet_allergens_and_closed_restaurants(client):
    veg = _register(client, "veg@example.com", diet="veg", allergens=["peanut"])
    denied_meat = client.post(
        "/api/cart/items",
        headers=veg,
        json={"dish_id": "D0002", "quantity": 1},
    )
    assert denied_meat.status_code == 409

    denied_peanut = client.post(
        "/api/cart/items",
        headers=veg,
        json={"dish_id": "D0010", "quantity": 1},
    )
    assert denied_peanut.status_code == 409

    closed = client.post(
        "/api/cart/items",
        headers=veg,
        json={"dish_id": "D0301", "quantity": 1},
    )
    assert closed.status_code == 409

    added = client.post(
        "/api/cart/items",
        headers=veg,
        json={"dish_id": "D0001", "quantity": 1},
    )
    assert added.status_code == 200
    assert added.json()["items"][0]["dish_id"] == "D0001"

    jain = _register(client, "jain@example.com", diet="jain")
    denied_jain = client.post(
        "/api/cart/items",
        headers=jain,
        json={"dish_id": "D0001", "quantity": 1},
    )
    assert denied_jain.status_code == 409

    egg = _register(client, "egg@example.com", diet="eggetarian")
    allowed_egg = client.post(
        "/api/cart/items",
        headers=egg,
        json={"dish_id": "D0056", "quantity": 1},
    )
    assert allowed_egg.status_code == 200


def test_cart_rejects_a_second_restaurant_and_hides_other_users_carts(client):
    first = _register(client, "one@example.com", budget=5000)
    second = _register(client, "two@example.com", budget=5000)
    assert (
        client.post(
            "/api/cart/items",
            headers=first,
            json={"dish_id": "D0001", "quantity": 1},
        ).status_code
        == 200
    )
    other_menu = client.get("/api/restaurants/R002/menu", headers=first).json()
    mixed = client.post(
        "/api/cart/items",
        headers=first,
        json={"dish_id": other_menu[0]["id"], "quantity": 1},
    )
    assert mixed.status_code == 409

    other_cart = client.get("/api/cart", headers=second)
    assert other_cart.status_code == 200
    assert other_cart.json()["items"] == []


def test_preview_requires_reconfirmation_above_budget_and_2000(client):
    headers = _register(client, "budget@example.com", budget=300)
    client.post("/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 1})
    preview = client.post("/api/orders/preview", headers=headers, json={"reconfirm": False})
    assert preview.status_code == 200
    body = preview.json()
    assert body["requires_reconfirmation"] is True
    assert body["confirmation_id"] is None

    blocked = client.post(
        "/api/orders",
        headers=headers,
        json={"confirmation_id": "missing"},
    )
    assert blocked.status_code == 404

    confirmed = client.post("/api/orders/preview", headers=headers, json={"reconfirm": True})
    assert confirmed.status_code == 200
    assert confirmed.json()["kind"] == "reconfirm"
    placed = client.post(
        "/api/orders",
        headers=headers,
        json={"confirmation_id": confirmed.json()["confirmation_id"]},
    )
    assert placed.status_code == 200
    assert placed.json()["status"] == "PLACED"
    assert placed.json()["items"][0]["dish_id"] == "D0001"


def test_order_placement_confirmation_and_ownership(client, engine):
    owner = _register(client, "owner@example.com", budget=5000)
    stranger = _register(client, "stranger@example.com", budget=5000)
    client.post("/api/cart/items", headers=owner, json={"dish_id": "D0001", "quantity": 1})

    missing = client.post("/api/orders", headers=owner, json={"confirmation_id": "nope"})
    assert missing.status_code == 404

    preview = client.post("/api/orders/preview", headers=owner, json={})
    confirmation_id = preview.json()["confirmation_id"]
    assert confirmation_id

    client.post("/api/cart/items", headers=owner, json={"dish_id": "D0005", "quantity": 1})
    changed = client.post(
        "/api/orders",
        headers=owner,
        json={"confirmation_id": confirmation_id},
    )
    assert changed.status_code == 409

    preview = client.post("/api/orders/preview", headers=owner, json={})
    confirmation_id = preview.json()["confirmation_id"]
    placed = client.post(
        "/api/orders",
        headers=owner,
        json={"confirmation_id": confirmation_id},
    )
    assert placed.status_code == 200
    order_id = placed.json()["id"]

    reused = client.post(
        "/api/orders",
        headers=owner,
        json={"confirmation_id": confirmation_id},
    )
    assert reused.status_code == 409

    hidden = client.get(f"/api/orders/{order_id}", headers=stranger)
    assert hidden.status_code == 404
    visible = client.get(f"/api/orders/{order_id}", headers=owner)
    assert visible.status_code == 200
    assert visible.json()["restaurant_id"] == "R001"

    factory = sessionmaker(bind=engine)
    session = factory()
    try:
        order = session.get(Order, order_id)
        assert order is not None
        owner_user = session.scalar(select(User).where(User.email == "owner@example.com"))
        assert owner_user is not None
        assert order.user_id == owner_user.id
    finally:
        session.close()


def test_expired_confirmation_cannot_place_an_order(client, engine):
    headers = _register(client, "expiry@example.com", budget=5000)
    client.post("/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 1})
    preview = client.post("/api/orders/preview", headers=headers, json={})
    confirmation_id = preview.json()["confirmation_id"]

    factory = sessionmaker(bind=engine)
    session = factory()
    try:
        confirmation = session.get(OrderConfirmation, confirmation_id)
        assert confirmation is not None
        confirmation.expires_at = datetime.now(UTC) - timedelta(minutes=1)
        session.commit()
    finally:
        session.close()

    expired = client.post(
        "/api/orders",
        headers=headers,
        json={"confirmation_id": confirmation_id},
    )
    assert expired.status_code == 409


def test_one_confirmation_places_only_one_order_under_concurrency(client, engine):
    headers = _register(client, "race@example.com", budget=5000)
    client.post("/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 1})
    preview = client.post("/api/orders/preview", headers=headers, json={})
    confirmation_id = preview.json()["confirmation_id"]

    def place() -> int:
        response = client.post(
            "/api/orders",
            headers=headers,
            json={"confirmation_id": confirmation_id},
        )
        return response.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(lambda _: place(), range(2)))
    assert sorted(statuses) == [200, 409]

    factory = sessionmaker(bind=engine)
    session = factory()
    try:
        orders = session.scalars(
            select(Order).where(Order.confirmation_id == confirmation_id)
        ).all()
        assert len(orders) == 1
    finally:
        session.close()


def test_order_history_lists_only_the_signed_in_users_orders(client):
    owner = _register(client, "history-owner@example.com", budget=5000)
    stranger = _register(client, "history-stranger@example.com", budget=5000)

    unauthenticated = client.get("/api/orders")
    assert unauthenticated.status_code == 401

    empty = client.get("/api/orders", headers=owner)
    assert empty.status_code == 200
    assert empty.json() == []

    client.post("/api/cart/items", headers=owner, json={"dish_id": "D0001", "quantity": 1})
    preview = client.post("/api/orders/preview", headers=owner, json={})
    placed = client.post(
        "/api/orders",
        headers=owner,
        json={"confirmation_id": preview.json()["confirmation_id"]},
    )
    assert placed.status_code == 200
    order_id = placed.json()["id"]

    history = client.get("/api/orders", headers=owner)
    assert history.status_code == 200
    assert [item["id"] for item in history.json()] == [order_id]
    assert history.json()[0]["status"] == "PLACED"

    stranger_history = client.get("/api/orders", headers=stranger)
    assert stranger_history.status_code == 200
    assert stranger_history.json() == []
    hidden = client.get(f"/api/orders/{order_id}", headers=stranger)
    assert hidden.status_code == 404


def test_profile_null_budget_does_not_clear_the_stored_budget(client):
    headers = _register(client, "budget-null@example.com", budget=500)
    cleared = client.put("/api/profile", headers=headers, json={"budget": None})
    assert cleared.status_code == 200
    assert cleared.json()["budget"] == 500

    unchanged = client.put("/api/profile", headers=headers, json={"diet": "veg"})
    assert unchanged.status_code == 200
    assert unchanged.json()["budget"] == 500

    updated = client.put("/api/profile", headers=headers, json={"budget": 250})
    assert updated.status_code == 200
    assert updated.json()["budget"] == 250


def test_tracking_status_and_cancellation(client, engine):
    headers = _register(client, "track@example.com", budget=5000)
    client.post("/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 1})
    preview = client.post("/api/orders/preview", headers=headers, json={})
    placed = client.post(
        "/api/orders",
        headers=headers,
        json={"confirmation_id": preview.json()["confirmation_id"]},
    )
    order_id = placed.json()["id"]

    factory = sessionmaker(bind=engine)
    session = factory()
    try:
        order = session.get(Order, order_id)
        assert order is not None
        order.placed_at = datetime.now(UTC) - timedelta(minutes=6)
        session.commit()
    finally:
        session.close()

    tracked = client.get(f"/api/orders/{order_id}", headers=headers)
    assert tracked.status_code == 200
    assert tracked.json()["status"] == "PREPARING"

    cancelled = client.post(f"/api/orders/{order_id}/cancel", headers=headers)
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "CANCELLED"

    session = factory()
    try:
        order = session.get(Order, order_id)
        assert order is not None
        order.status = "OUT_FOR_DELIVERY"
        order.placed_at = datetime.now(UTC) - timedelta(minutes=10)
        session.commit()
    finally:
        session.close()
    blocked = client.post(f"/api/orders/{order_id}/cancel", headers=headers)
    assert blocked.status_code == 409


def test_duplicate_registration_and_invalid_coordinates(client):
    body = {
        "email": "dup@example.com",
        "password": "correct-horse",
        "diet": "veg",
        "allergens": [],
        "city": "Bengaluru",
        "budget": 500,
        "address": "12 MG Road",
        "lat": 12.9716,
        "lng": 77.5946,
    }
    assert client.post("/api/auth/register", json=body).status_code == 200
    duplicate = client.post("/api/auth/register", json=body)
    assert duplicate.status_code == 409
    assert "password" not in duplicate.text

    bad_lat = client.post("/api/auth/register", json={**body, "email": "badlat@example.com", "lat": 90.1})
    bad_lng = client.post(
        "/api/auth/register",
        json={**body, "email": "badlng@example.com", "lng": -180.1},
    )
    assert bad_lat.status_code == 422
    assert bad_lng.status_code == 422

    edge = client.post(
        "/api/auth/register",
        json={**body, "email": "edge@example.com", "lat": 90, "lng": 180},
    )
    assert edge.status_code == 200
    headers = {"Authorization": f"Bearer {edge.json()['token']}"}
    assert client.put("/api/profile", headers=headers, json={"lat": -90, "lng": -180}).status_code == 200
    assert client.put("/api/profile", headers=headers, json={"lat": -90.1}).status_code == 422

    missing = client.post(
        "/api/auth/register",
        json={
            "email": "centroid@example.com",
            "password": "correct-horse",
            "diet": "veg",
            "allergens": [],
            "city": "Bengaluru",
            "budget": 500,
        },
    )
    assert missing.status_code == 200
    profile = client.get(
        "/api/profile",
        headers={"Authorization": f"Bearer {missing.json()['token']}"},
    )
    assert profile.json()["lat"] is not None
    assert profile.json()["lng"] is not None


def test_concurrent_duplicate_registration_returns_conflict(client):
    body = {
        "email": "sametime@example.com",
        "password": "correct-horse",
        "diet": "veg",
        "allergens": [],
        "city": "Bengaluru",
        "budget": 500,
    }

    def register() -> int:
        return client.post("/api/auth/register", json=body).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(lambda _: register(), range(2)))
    assert sorted(statuses) == [200, 409]


def test_concurrent_first_cart_creation_keeps_one_cart(client, engine):
    headers = _register(client, "firstcart@example.com")

    def add() -> int:
        return client.post(
            "/api/cart/items",
            headers=headers,
            json={"dish_id": "D0001", "quantity": 1},
        ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(lambda _: add(), range(2)))
    assert statuses == [200, 200]
    cart = client.get("/api/cart", headers=headers)
    assert cart.status_code == 200
    assert cart.json()["items"][0]["quantity"] == 2

    factory = sessionmaker(bind=engine)
    session = factory()
    try:
        user = session.scalar(select(User).where(User.email == "firstcart@example.com"))
        assert user is not None
        carts = session.scalars(select(Cart).where(Cart.user_id == user.id)).all()
        assert len(carts) == 1
    finally:
        session.close()


def test_cart_quantity_limit_and_revalidation(client, engine):
    headers = _register(client, "limit@example.com", diet="nonveg")
    added = client.post("/api/cart/items", headers=headers, json={"dish_id": "D0002", "quantity": 15})
    assert added.status_code == 200
    overflow = client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": "D0002", "quantity": 6},
    )
    assert overflow.status_code == 409
    cart = client.get("/api/cart", headers=headers).json()
    assert cart["items"][0]["quantity"] == 15
    dish_price = cart["items"][0]["unit_price"]

    factory = sessionmaker(bind=engine)
    session = factory()
    try:
        dish = session.get(Dish, "D0002")
        assert dish is not None
        assert dish_price == dish.price
    finally:
        session.close()

    assert client.put("/api/profile", headers=headers, json={"diet": "veg"}).status_code == 200
    blocked = client.patch("/api/cart/items/D0002", headers=headers, json={"quantity": 2})
    assert blocked.status_code == 409

    closed_headers = _register(client, "closedqty@example.com", diet="veg")
    session = factory()
    try:
        user = session.scalar(select(User).where(User.email == "closedqty@example.com"))
        dish = session.get(Dish, "D0301")
        assert user is not None and dish is not None
        cart_row = Cart(id="closed-cart", user_id=user.id)
        session.add(cart_row)
        session.flush()
        session.add(CartItem(cart_id=cart_row.id, dish_id=dish.id, quantity=1))
        session.commit()
    finally:
        session.close()
    closed_update = client.patch(
        "/api/cart/items/D0301",
        headers=closed_headers,
        json={"quantity": 2},
    )
    assert closed_update.status_code == 409


def test_stranger_cannot_use_confirmation_or_cancel_order(client):
    owner = _register(client, "confirm-owner@example.com", budget=5000)
    stranger = _register(client, "confirm-stranger@example.com", budget=5000)
    client.post("/api/cart/items", headers=owner, json={"dish_id": "D0001", "quantity": 1})
    preview = client.post("/api/orders/preview", headers=owner, json={})
    confirmation_id = preview.json()["confirmation_id"]
    stolen = client.post(
        "/api/orders",
        headers=stranger,
        json={"confirmation_id": confirmation_id},
    )
    assert stolen.status_code == 404
    placed = client.post(
        "/api/orders",
        headers=owner,
        json={"confirmation_id": confirmation_id},
    )
    assert placed.status_code == 200
    order_id = placed.json()["id"]
    assert client.post(f"/api/orders/{order_id}/cancel", headers=stranger).status_code == 404
    assert client.get(f"/api/orders/{order_id}", headers=owner).json()["status"] == "PLACED"


def test_cancellation_is_blocked_once_the_simulator_reaches_out_for_delivery(client, engine):
    headers = _register(client, "cancel-late@example.com", budget=5000)
    client.post("/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 1})
    preview = client.post("/api/orders/preview", headers=headers, json={})
    placed = client.post(
        "/api/orders",
        headers=headers,
        json={"confirmation_id": preview.json()["confirmation_id"]},
    )
    order_id = placed.json()["id"]

    factory = sessionmaker(bind=engine)
    session = factory()
    try:
        order = session.get(Order, order_id)
        assert order is not None
        order.placed_at = datetime.now(UTC) - timedelta(minutes=10)
        session.commit()
    finally:
        session.close()

    tracked = client.get(f"/api/orders/{order_id}", headers=headers)
    assert tracked.json()["status"] == "OUT_FOR_DELIVERY"
    blocked = client.post(f"/api/orders/{order_id}/cancel", headers=headers)
    assert blocked.status_code == 409
