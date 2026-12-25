"""Straight-line travel time at 25 km/h."""

import math

TRAVEL_KMH = 25.0


def distance_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    radius_km = 6371.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lng = math.radians(lng2 - lng1)
    hav = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lng / 2) ** 2
    return 2 * radius_km * math.asin(math.sqrt(hav))


def travel_minutes(distance: float) -> int:
    if distance <= 0:
        return 0
    return math.ceil((distance / TRAVEL_KMH) * 60)


def delivery_eta_minutes(prep_minutes: int, distance: float) -> int:
    return prep_minutes + travel_minutes(distance)
