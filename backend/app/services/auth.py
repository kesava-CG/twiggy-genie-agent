"""Registration, login, profiles and eval users."""

import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.errors import CommerceError
from backend.app.models import Profile, User
from backend.app.schemas.commerce import (
    EvalTokenRequest,
    LoginRequest,
    ProfileResponse,
    ProfileUpdate,
    RegisterRequest,
)
from backend.app.security import create_access_token, hash_password, verify_password
from backend.app.services.guardrails import normalize_allergens
from backend.app.services.location import city_centroid


def normalize_display_name(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(value.split())
    return cleaned or None


def _profile_response(user: User, profile: Profile) -> ProfileResponse:
    return ProfileResponse(
        user_id=user.id,
        email=user.email,
        display_name=profile.display_name,
        diet=profile.diet,  # type: ignore[arg-type]
        allergens=list(profile.allergens),
        city=profile.city,
        budget=profile.budget,
        address=profile.address,
        lat=profile.lat,
        lng=profile.lng,
    )


def register_user(session: Session, body: RegisterRequest) -> str:
    existing = session.scalar(select(User).where(User.email == body.email))
    if existing is not None:
        raise CommerceError(409, "Email is already registered")
    allergens = normalize_allergens(body.allergens)
    lat, lng = body.lat, body.lng
    if lat is None or lng is None:
        lat, lng = city_centroid(session, body.city)
    user = User(
        id=str(uuid.uuid4()),
        email=str(body.email),
        password_hash=hash_password(body.password),
        is_eval=False,
    )
    session.add(user)
    try:
        session.flush()
    except IntegrityError as exc:
        raise CommerceError(409, "Email is already registered") from exc
    session.add(
        Profile(
            user_id=user.id,
            display_name=normalize_display_name(body.display_name),
            diet=body.diet,
            allergens=allergens,
            city=body.city,
            budget=body.budget,
            address=body.address,
            lat=lat,
            lng=lng,
        )
    )
    session.flush()
    return create_access_token(user.id)


def login_user(session: Session, body: LoginRequest) -> str:
    user = session.scalar(select(User).where(User.email == str(body.email)))
    if user is None or user.password_hash is None:
        raise CommerceError(401, "Invalid email or password")
    if not verify_password(body.password, user.password_hash):
        raise CommerceError(401, "Invalid email or password")
    return create_access_token(user.id)


def create_eval_user(session: Session, body: EvalTokenRequest) -> str:
    allergens = normalize_allergens(body.allergens)
    lat, lng = city_centroid(session, body.city)
    user = User(id=str(uuid.uuid4()), email=None, password_hash=None, is_eval=True)
    session.add(user)
    session.flush()
    session.add(
        Profile(
            user_id=user.id,
            display_name=None,
            diet=body.diet,
            allergens=allergens,
            city=body.city,
            budget=body.budget,
            address=None,
            lat=lat,
            lng=lng,
        )
    )
    session.flush()
    return create_access_token(user.id)


def get_profile(session: Session, user: User) -> ProfileResponse:
    profile = session.get(Profile, user.id)
    if profile is None:
        raise CommerceError(404, "Profile not found")
    return _profile_response(user, profile)


def update_profile(session: Session, user: User, body: ProfileUpdate) -> ProfileResponse:
    profile = session.get(Profile, user.id)
    if profile is None:
        raise CommerceError(404, "Profile not found")
    if "display_name" in body.model_fields_set:
        profile.display_name = normalize_display_name(body.display_name)
    if body.diet is not None:
        profile.diet = body.diet
    if body.allergens is not None:
        profile.allergens = normalize_allergens(body.allergens)
    if body.city is not None:
        profile.city = body.city
    if body.budget is not None:
        profile.budget = body.budget
    if body.address is not None:
        profile.address = body.address
    if body.lat is not None:
        profile.lat = body.lat
    if body.lng is not None:
        profile.lng = body.lng
    if body.city is not None and body.lat is None and body.lng is None:
        profile.lat, profile.lng = city_centroid(session, profile.city)
    session.flush()
    return _profile_response(user, profile)
