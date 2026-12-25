from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi.testclient import TestClient

from backend.app.config import get_settings
from backend.app.security import create_access_token, read_access_token
from tests.conftest import TEST_JWT_SECRET


def _token(payload: dict, algorithm: str = "HS256") -> str:
    return jwt.encode(payload, TEST_JWT_SECRET, algorithm=algorithm)


def test_access_token_round_trip_requires_subject_and_expiry():
    token = create_access_token("user-1")
    assert read_access_token(token) == "user-1"
    payload = jwt.decode(token, TEST_JWT_SECRET, algorithms=["HS256"])
    assert payload["sub"] == "user-1"
    assert "exp" in payload


def test_token_without_expiry_is_rejected():
    token = _token({"sub": "user-1"})
    with pytest.raises(jwt.PyJWTError):
        read_access_token(token)


def test_expired_tampered_and_wrong_algorithm_tokens_are_rejected():
    expired = _token({"sub": "user-1", "exp": datetime.now(UTC) - timedelta(minutes=1)})
    with pytest.raises(jwt.PyJWTError):
        read_access_token(expired)

    valid = create_access_token("user-1")
    with pytest.raises(jwt.PyJWTError):
        read_access_token(valid + "tampered")

    other_alg = _token(
        {"sub": "user-1", "exp": datetime.now(UTC) + timedelta(minutes=5)},
        algorithm="HS512",
    )
    with pytest.raises(jwt.PyJWTError):
        read_access_token(other_alg)


def test_http_rejects_missing_expired_and_invalid_tokens(client: TestClient):
    registered = client.post(
        "/api/auth/register",
        json={
            "email": "token@example.com",
            "password": "correct-horse",
            "diet": "veg",
            "allergens": [],
            "city": "Bengaluru",
            "budget": 500,
            "address": "12 MG Road",
        },
    )
    assert registered.status_code == 200
    user_id = client.get(
        "/api/profile",
        headers={"Authorization": f"Bearer {registered.json()['token']}"},
    ).json()["user_id"]

    missing_exp = _token({"sub": user_id})
    expired = _token({"sub": user_id, "exp": datetime.now(UTC) - timedelta(minutes=1)})
    wrong_alg = _token(
        {"sub": user_id, "exp": datetime.now(UTC) + timedelta(minutes=5)},
        algorithm="HS512",
    )
    for token in (missing_exp, expired, wrong_alg, "not-a-token"):
        response = client.get("/api/profile", headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 401

    assert client.get("/api/cart").status_code == 401
    assert get_settings().jwt_secret == TEST_JWT_SECRET
