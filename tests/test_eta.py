from datetime import UTC, datetime, timedelta

from backend.app.services.eta import delivery_eta_minutes, distance_km, travel_minutes
from backend.app.services.orders import derived_status


def test_same_point_has_zero_travel_time():
    assert distance_km(12.97, 77.59, 12.97, 77.59) == 0
    assert travel_minutes(0) == 0


def test_eta_adds_prep_time_to_travel_at_25_kmh():
    # 25 km at 25 km/h is 60 minutes.
    assert travel_minutes(25) == 60
    assert delivery_eta_minutes(15, 25) == 75


def test_travel_minutes_round_up_a_partial_minute():
    # A short hop still takes a whole minute once travel has started.
    assert travel_minutes(0.1) == 1


def test_status_advances_from_order_time():
    placed = datetime(2026, 12, 25, 10, 0, tzinfo=UTC)
    assert derived_status(placed, 30, placed + timedelta(minutes=1)) == "PLACED"
    assert derived_status(placed, 30, placed + timedelta(minutes=2)) == "ACCEPTED"
    assert derived_status(placed, 30, placed + timedelta(minutes=5)) == "PREPARING"
    assert derived_status(placed, 30, placed + timedelta(minutes=10)) == "OUT_FOR_DELIVERY"
    assert derived_status(placed, 30, placed + timedelta(minutes=30)) == "DELIVERED"


def test_status_boundaries_keep_the_five_stages_in_order():
    placed = datetime(2026, 12, 25, 10, 0, tzinfo=UTC)
    assert derived_status(placed, 30, placed + timedelta(minutes=1, seconds=59)) == "PLACED"
    assert derived_status(placed, 30, placed + timedelta(minutes=4, seconds=59)) == "ACCEPTED"
    assert derived_status(placed, 30, placed + timedelta(minutes=9, seconds=59)) == "PREPARING"
    assert derived_status(placed, 30, placed + timedelta(minutes=29, seconds=59)) == "OUT_FOR_DELIVERY"
    # An ETA shorter than 11 minutes still passes through OUT_FOR_DELIVERY.
    assert derived_status(placed, 8, placed + timedelta(minutes=10)) == "OUT_FOR_DELIVERY"
    assert derived_status(placed, 8, placed + timedelta(minutes=11)) == "DELIVERED"
