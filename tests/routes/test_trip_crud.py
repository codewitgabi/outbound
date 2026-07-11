from sqlalchemy import select

from api.v1.models.user import User
from api.v1.services.trip import trip_service


def _auth_headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def _signup_and_login(client, email: str) -> str:
    await client.post("/api/v1/auth/signup", json={"email": email, "password": "testpass123"})
    resp = await client.post("/api/v1/auth/login", json={"email": email, "password": "testpass123"})
    return resp.json()["data"]["access_token"]


async def _user_id_by_email(db_session, email: str):
    user = await db_session.scalar(select(User).where(User.email == email))
    return user.id


async def _create_trip(db_session, user_id, **field_overrides):
    """Trips only ever start via the AI chat flow (create_draft_trip) — this
    mirrors that for REST-endpoint test setup, since POST /trips no longer exists."""
    trip = await trip_service.create_draft_trip(db_session, user_id)
    if field_overrides:
        trip = await trip_service.update_trip_fields(db_session, trip, field_overrides)
    return trip


async def test_trip_creation_not_exposed_over_rest(client):
    token = await _signup_and_login(client, "trip_crud_no_create@example.com")
    resp = await client.post(
        "/api/v1/trips", json={"name": "Should not work"}, headers=_auth_headers(token)
    )
    assert resp.status_code in (404, 405)


async def test_get_trip(client, db_session):
    token = await _signup_and_login(client, "trip_crud_1@example.com")
    user_id = await _user_id_by_email(db_session, "trip_crud_1@example.com")
    trip = await _create_trip(db_session, user_id, name="Lagos trip", destinations=["LOS"], travelers=2)

    resp = await client.get(f"/api/v1/trips/{trip.id}", headers=_auth_headers(token))
    assert resp.status_code == 200
    assert resp.json()["data"]["name"] == "Lagos trip"


async def test_get_trip_not_found_for_other_user(client, db_session):
    await _signup_and_login(client, "trip_crud_owner@example.com")
    token_b = await _signup_and_login(client, "trip_crud_intruder@example.com")

    owner_id = await _user_id_by_email(db_session, "trip_crud_owner@example.com")
    trip = await _create_trip(db_session, owner_id, name="Private trip")

    resp = await client.get(f"/api/v1/trips/{trip.id}", headers=_auth_headers(token_b))
    assert resp.status_code == 404


async def test_list_trips(client, db_session):
    token = await _signup_and_login(client, "trip_crud_3@example.com")
    user_id = await _user_id_by_email(db_session, "trip_crud_3@example.com")
    await _create_trip(db_session, user_id, name="Trip A")
    await _create_trip(db_session, user_id, name="Trip B")

    resp = await client.get("/api/v1/trips", headers=_auth_headers(token))
    assert resp.status_code == 200
    names = {t["name"] for t in resp.json()["data"]}
    assert {"Trip A", "Trip B"} <= names


async def test_update_trip(client, db_session):
    token = await _signup_and_login(client, "trip_crud_4@example.com")
    user_id = await _user_id_by_email(db_session, "trip_crud_4@example.com")
    trip = await _create_trip(db_session, user_id, name="Trip to update")

    resp = await client.patch(
        f"/api/v1/trips/{trip.id}", json={"travelers": 5}, headers=_auth_headers(token)
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["travelers"] == 5


async def test_update_trip_rejects_bad_dates(client, db_session):
    token = await _signup_and_login(client, "trip_crud_5@example.com")
    user_id = await _user_id_by_email(db_session, "trip_crud_5@example.com")
    trip = await _create_trip(db_session, user_id, name="Trip")

    resp = await client.patch(
        f"/api/v1/trips/{trip.id}",
        json={"start_date": "2026-08-10", "end_date": "2026-08-01"},
        headers=_auth_headers(token),
    )
    assert resp.status_code == 422


async def test_status_transition(client, db_session):
    token = await _signup_and_login(client, "trip_crud_6@example.com")
    user_id = await _user_id_by_email(db_session, "trip_crud_6@example.com")
    trip = await _create_trip(db_session, user_id, name="Trip")
    headers = _auth_headers(token)

    resp = await client.post(
        f"/api/v1/trips/{trip.id}/status", json={"status": "booking"}, headers=headers
    )
    assert resp.status_code == 409

    resp = await client.post(
        f"/api/v1/trips/{trip.id}/status", json={"status": "planning"}, headers=headers
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["status"] == "planning"


async def test_delete_trip(client, db_session):
    token = await _signup_and_login(client, "trip_crud_7@example.com")
    user_id = await _user_id_by_email(db_session, "trip_crud_7@example.com")
    trip = await _create_trip(db_session, user_id, name="Trip to delete")
    headers = _auth_headers(token)

    resp = await client.delete(f"/api/v1/trips/{trip.id}", headers=headers)
    assert resp.status_code == 200

    resp = await client.get(f"/api/v1/trips/{trip.id}", headers=headers)
    assert resp.status_code == 404
