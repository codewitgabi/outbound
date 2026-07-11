import uuid

import pytest
from fastapi import HTTPException

from api.v1.models.trip import TripStatus
from api.v1.models.user import User
from api.v1.services.trip import trip_service
from api.v1.utils.security import hash_password


async def _make_trip(db_session, user):
    """A trip only ever starts as a bare Draft (via the AI chat flow's
    create_draft_trip) — everything else is applied through update_trip_fields,
    the same path a confirmed AI proposal or a PATCH request would take."""
    trip = await trip_service.create_draft_trip(db_session, user.id)
    return await trip_service.update_trip_fields(db_session, trip, {"destinations": ["LOS"]})


async def test_create_draft_trip_starts_minimal_and_in_draft(db_session, test_user):
    trip = await trip_service.create_draft_trip(db_session, test_user.id)
    assert trip.status == TripStatus.DRAFT
    assert trip.destinations == []


async def test_update_trip_fields_resolves_destinations(db_session, test_user):
    trip = await _make_trip(db_session, test_user)
    assert trip.destinations == [{"iata_code": "LOS", "city": "Lagos", "country": "Nigeria"}]


async def test_update_trip_fields_rejects_unknown_iata_code(db_session, test_user):
    trip = await trip_service.create_draft_trip(db_session, test_user.id)
    with pytest.raises(HTTPException) as exc_info:
        await trip_service.update_trip_fields(db_session, trip, {"destinations": ["ZZZ"]})
    assert exc_info.value.status_code == 422


async def test_get_trip_not_found_for_other_user(db_session, test_user):
    trip = await _make_trip(db_session, test_user)

    other_user = User(
        email=f"other_{uuid.uuid4().hex[:12]}@example.com",
        hashed_password=hash_password("testpass123"),
    )
    db_session.add(other_user)
    await db_session.flush()

    with pytest.raises(HTTPException) as exc_info:
        await trip_service.get_trip(db_session, trip.id, other_user.id)
    assert exc_info.value.status_code == 404


async def test_get_trip_not_found_for_missing_trip(db_session, test_user):
    with pytest.raises(HTTPException) as exc_info:
        await trip_service.get_trip(db_session, uuid.uuid4(), test_user.id)
    assert exc_info.value.status_code == 404


@pytest.mark.parametrize(
    "from_status,to_status,should_succeed",
    [
        (TripStatus.DRAFT, TripStatus.PLANNING, True),
        (TripStatus.DRAFT, TripStatus.CANCELLED, True),
        (TripStatus.DRAFT, TripStatus.BOOKING, False),
        (TripStatus.PLANNING, TripStatus.BOOKING, True),
        (TripStatus.PLANNING, TripStatus.DRAFT, False),
        (TripStatus.BOOKING, TripStatus.PREPARING, True),
        (TripStatus.PREPARING, TripStatus.TRAVELLING, True),
        (TripStatus.TRAVELLING, TripStatus.COMPLETED, True),
        (TripStatus.TRAVELLING, TripStatus.CANCELLED, False),
        (TripStatus.COMPLETED, TripStatus.PLANNING, False),
        (TripStatus.CANCELLED, TripStatus.DRAFT, False),
    ],
)
async def test_status_transitions(db_session, test_user, from_status, to_status, should_succeed):
    trip = await _make_trip(db_session, test_user)
    trip.status = from_status
    await db_session.flush()

    if should_succeed:
        updated = await trip_service.transition_status(db_session, trip, to_status)
        assert updated.status == to_status
    else:
        with pytest.raises(HTTPException) as exc_info:
            await trip_service.transition_status(db_session, trip, to_status)
        assert exc_info.value.status_code == 409


async def test_update_rejects_bad_date_order(db_session, test_user):
    trip = await _make_trip(db_session, test_user)
    with pytest.raises(HTTPException) as exc_info:
        await trip_service.update_trip_fields(
            db_session,
            trip,
            {"start_date": "2026-08-10", "end_date": "2026-08-01"},
        )
    assert exc_info.value.status_code == 422


async def test_update_rejects_negative_budget(db_session, test_user):
    trip = await _make_trip(db_session, test_user)
    with pytest.raises(HTTPException) as exc_info:
        await trip_service.update_trip_fields(db_session, trip, {"budget": -10})
    assert exc_info.value.status_code == 422


async def test_update_rejects_zero_travelers(db_session, test_user):
    trip = await _make_trip(db_session, test_user)
    with pytest.raises(HTTPException) as exc_info:
        await trip_service.update_trip_fields(db_session, trip, {"travelers": 0})
    assert exc_info.value.status_code == 422


async def test_update_applies_valid_fields(db_session, test_user):
    trip = await _make_trip(db_session, test_user)
    updated = await trip_service.update_trip_fields(
        db_session, trip, {"travelers": 4, "currency": "eur"}
    )
    assert updated.travelers == 4
    assert updated.currency == "EUR"


async def test_update_wraps_user_provided_itinerary(db_session, test_user):
    trip = await _make_trip(db_session, test_user)
    updated = await trip_service.update_trip_fields(
        db_session, trip, {"itinerary": "Day 1: rest. Day 2: museum."}
    )
    assert updated.itinerary == {"summary": "Day 1: rest. Day 2: museum.", "source": "user"}


async def test_delete_trip(db_session, test_user):
    trip = await _make_trip(db_session, test_user)
    await trip_service.delete_trip(db_session, trip)
    with pytest.raises(HTTPException) as exc_info:
        await trip_service.get_trip(db_session, trip.id, test_user.id)
    assert exc_info.value.status_code == 404
