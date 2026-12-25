"""Resolve the point used for delivery ETA."""

import math

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.errors import CommerceError
from backend.app.models import Profile, Restaurant


def validate_coordinates(lat: float, lng: float) -> None:
    if not math.isfinite(lat) or not math.isfinite(lng):
        raise CommerceError(422, "Coordinates are invalid")
    if lat < -90 or lat > 90 or lng < -180 or lng > 180:
        raise CommerceError(422, "Coordinates are out of range")


def city_centroid(session: Session, city: str) -> tuple[float, float]:
    row = session.execute(
        select(func.avg(Restaurant.lat), func.avg(Restaurant.lng)).where(Restaurant.city == city)
    ).one()
    if row[0] is None or row[1] is None:
        raise CommerceError(422, f"Unknown city {city}")
    lat, lng = float(row[0]), float(row[1])
    validate_coordinates(lat, lng)
    return lat, lng


def profile_point(session: Session, profile: Profile) -> tuple[float, float]:
    if profile.lat is not None and profile.lng is not None:
        validate_coordinates(profile.lat, profile.lng)
        return profile.lat, profile.lng
    return city_centroid(session, profile.city)
