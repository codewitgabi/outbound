import uuid

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.v1.models.trip import Trip, TripStatus
from api.v1.models.trip_event import TripEvent, TripEventType
from api.v1.services.location import location_service

# Deterministic status-transition graph — never decided by the model.
TRIP_STATUS_TRANSITIONS: dict[TripStatus, set[TripStatus]] = {
    TripStatus.DRAFT: {TripStatus.PLANNING, TripStatus.CANCELLED},
    TripStatus.PLANNING: {TripStatus.BOOKING, TripStatus.CANCELLED},
    TripStatus.BOOKING: {TripStatus.PREPARING, TripStatus.CANCELLED},
    TripStatus.PREPARING: {TripStatus.TRAVELLING, TripStatus.CANCELLED},
    TripStatus.TRAVELLING: {TripStatus.COMPLETED},
    TripStatus.COMPLETED: set(),
    TripStatus.CANCELLED: set(),
}


class TripService:
    """Single source of truth for every Trip database mutation.

    Both the plain REST routes and the AI tool handlers call into this class —
    nothing else writes to the trips/trip_events tables directly.
    """

    async def log_event(
        self,
        db: AsyncSession,
        *,
        trip_id: uuid.UUID,
        user_id: uuid.UUID | None,
        event_type: TripEventType,
        payload: dict,
    ) -> TripEvent:
        event = TripEvent(
            trip_id=trip_id, user_id=user_id, event_type=event_type, payload=payload
        )
        db.add(event)
        return event

    async def _resolve_destinations(
        self, db: AsyncSession, iata_codes: list[str]
    ) -> list[dict]:
        destinations = []
        for code in iata_codes:
            location = await location_service.get_by_iata_code(db, code)
            if location is None:
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    f"Unknown IATA code: {code!r}. Use the location search tool to find a valid one.",
                )
            destinations.append(
                {
                    "iata_code": location.iata_code,
                    "city": location.city,
                    "country": location.country,
                }
            )
        return destinations

    async def get_trip(
        self, db: AsyncSession, trip_id: uuid.UUID, user_id: uuid.UUID
    ) -> Trip:
        trip = await db.get(Trip, trip_id)
        if trip is None or trip.user_id != user_id:
            # Deliberately the same 404 for "missing" and "not yours" — don't leak existence.
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Trip not found")
        return trip

    async def list_trips(self, db: AsyncSession, user_id: uuid.UUID) -> list[Trip]:
        stmt = (
            select(Trip).where(Trip.user_id == user_id).order_by(Trip.created_at.desc())
        )
        result = await db.execute(stmt)
        return list(result.scalars().all())

    async def create_draft_trip(self, db: AsyncSession, user_id: uuid.UUID) -> Trip:
        """Starting point for an AI chat session that hasn't named a trip yet."""
        trip = Trip(user_id=user_id, name="New trip")
        db.add(trip)
        await db.commit()
        await db.refresh(trip)
        return trip

    async def get_recent_chat_turns(
        self, db: AsyncSession, trip_id: uuid.UUID, limit: int = 10
    ) -> list[dict]:
        """The *relevant slice* of conversation for this trip — not the full log —
        pulled fresh from the DB rather than trusted from in-memory state."""
        stmt = (
            select(TripEvent)
            .where(
                TripEvent.trip_id == trip_id,
                TripEvent.event_type == TripEventType.CHAT_MESSAGE,
            )
            .order_by(TripEvent.created_at.desc())
            .limit(limit)
        )
        result = await db.execute(stmt)
        events = list(result.scalars().all())
        events.reverse()
        return [
            {"role": e.payload["role"], "content": e.payload["content"]} for e in events
        ]

    async def update_trip_fields(
        self, db: AsyncSession, trip: Trip, fields: dict
    ) -> Trip:
        """Applies a partial field update. Re-validates business rules regardless of
        whether `fields` already passed Pydantic validation upstream (guard.txt: schema
        conformance isn't semantic correctness — never trust a single validation pass
        for anything that writes to the database).
        """
        if "destinations" in fields and fields["destinations"] is not None:
            fields["destinations"] = await self._resolve_destinations(
                db, fields["destinations"]
            )

        merged_start = fields.get("start_date", trip.start_date)
        merged_end = fields.get("end_date", trip.end_date)
        if merged_start and merged_end and merged_end < merged_start:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "end_date must be on or after start_date",
            )

        if (
            "travelers" in fields
            and fields["travelers"] is not None
            and fields["travelers"] < 1
        ):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "travelers must be >= 1"
            )

        if "budget" in fields and fields["budget"] is not None and fields["budget"] < 0:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "budget must be >= 0"
            )

        applied = {}
        for field, value in fields.items():
            if value is None or not hasattr(trip, field):
                continue
            if field == "currency":
                value = value.upper()
            elif field == "itinerary" and isinstance(value, str):
                # A user-provided plan, saved verbatim — distinct from the
                # {"source": "ai"} shape AI-drafted itineraries are stored in.
                value = {"summary": value, "source": "user"}
            setattr(trip, field, value)
            applied[field] = value

        await self.log_event(
            db,
            trip_id=trip.id,
            user_id=trip.user_id,
            event_type=TripEventType.FIELDS_UPDATED,
            payload={"fields": {k: str(v) for k, v in applied.items()}},
        )
        await db.commit()
        await db.refresh(trip)
        return trip

    async def transition_status(
        self, db: AsyncSession, trip: Trip, new_status: TripStatus
    ) -> Trip:
        allowed = TRIP_STATUS_TRANSITIONS.get(trip.status, set())
        if new_status not in allowed:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"Cannot transition trip from '{trip.status.value}' to '{new_status.value}'",
            )

        old_status = trip.status
        trip.status = new_status

        await self.log_event(
            db,
            trip_id=trip.id,
            user_id=trip.user_id,
            event_type=TripEventType.STATUS_CHANGED,
            payload={"from": old_status.value, "to": new_status.value},
        )
        await db.commit()
        await db.refresh(trip)
        return trip

    async def delete_trip(self, db: AsyncSession, trip: Trip) -> None:
        await db.delete(trip)
        await db.commit()


trip_service = TripService()
