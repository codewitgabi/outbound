import uuid

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from ai.exceptions import AIEngineError
from ai.itinerary import generate_itinerary_summary
from ai.tools.schema import ToolSpec
from api.v1.models.trip import Trip, TripStatus
from api.v1.services.location import location_service
from api.v1.services.trip import trip_service
from api.v1.services.trip_proposal import trip_proposal_service
from api.v1.utils.logger import get_logger

logger = get_logger("trip_tools")


def _has_necessary_fields(trip: Trip) -> bool:
    return bool(trip.destinations) and trip.start_date and trip.end_date and trip.travelers >= 1


async def _verify_location_handler(
    db: AsyncSession, trip_id: uuid.UUID, user_id: uuid.UUID, arguments: dict
) -> dict:
    query = str(arguments.get("query", "")).strip()
    matches = await location_service.search(db, query)

    results = [{"iata_code": m.iata_code, "city": m.city, "country": m.country} for m in matches]

    if not results:
        return {"status": "not_found", "query": query, "matches": []}
    if len(results) == 1:
        return {"status": "verified", "matches": results}
    return {"status": "ambiguous", "query": query, "matches": results}


async def _stage_proposal_handler(
    db: AsyncSession, trip_id: uuid.UUID, user_id: uuid.UUID, arguments: dict
) -> dict:
    new_fields = arguments.get("fields") or {}
    ready_for_review = bool(arguments.get("ready_for_review", False))

    proposal = await trip_proposal_service.stage_fields(
        db, trip_id=trip_id, user_id=user_id, fields=new_fields
    )
    return {
        "status": "staged",
        "proposal_id": str(proposal.id),
        "fields": proposal.proposed_fields,  # the full merged draft, not just what changed
        "ready_for_review": ready_for_review,
        "note": "Staged only — not saved to the trip until the user confirms.",
    }


async def _confirm_proposal_handler(
    db: AsyncSession, trip_id: uuid.UUID, user_id: uuid.UUID, arguments: dict
) -> dict:
    """The ONLY path that writes to a live Trip row from the chat flow. Only
    reachable when the model calls it — which the system prompt restricts to
    cases where the user has just given clear, explicit confirmation. The
    write itself is fully deterministic (TripProposalService re-validates the
    proposed fields against the same rules PATCH /trips/{id} uses)."""
    raw_proposal_id = arguments.get("proposal_id")
    try:
        proposal_id = uuid.UUID(str(raw_proposal_id))
    except (ValueError, TypeError) as exc:
        logger.warning(
            "confirm_proposal called with an invalid proposal_id",
            extra={
                "trip_id": str(trip_id),
                "raw_proposal_id": raw_proposal_id,
                "error_type": type(exc).__name__,
            },
        )
        return {"error": f"Invalid proposal_id: {raw_proposal_id!r}"}

    trip = await trip_proposal_service.confirm_proposal(db, trip_id, proposal_id, user_id)

    # Deterministic, not model-decided: once the key details a Draft was
    # missing (destinations, dates, travelers) are actually confirmed, the
    # trip has moved from "exists but incomplete" to "being actively shaped" —
    # i.e. Planning, per the product's own lifecycle definition.
    if trip.status == TripStatus.DRAFT and _has_necessary_fields(trip):
        trip = await trip_service.transition_status(db, trip, TripStatus.PLANNING)

    result: dict = {
        "status": "confirmed",
        "trip_id": str(trip.id),
        "trip_status": trip.status.value,
    }

    # If the user already provided their own plan, it's already on the trip by
    # now (applied above via confirm_proposal -> update_trip_fields) — never
    # overwrite a user-provided itinerary with a generated one.
    if _has_necessary_fields(trip) and not trip.itinerary:
        try:
            summary = await generate_itinerary_summary(trip)
            trip = await trip_service.update_trip_fields(
                db, trip, {"itinerary": {"summary": summary, "source": "ai"}}
            )
            result["itinerary_generated"] = True
            result["itinerary_summary"] = summary
        except AIEngineError as exc:
            logger.error(
                "Itinerary generation failed after confirm_proposal",
                extra={
                    "trip_id": str(trip.id),
                    "error_type": type(exc).__name__,
                    "error_message": str(exc),
                },
                exc_info=True,
            )
            result["itinerary_generated"] = False
            result["itinerary_error"] = str(exc)

    return result


async def _start_booking_handler(
    db: AsyncSession, trip_id: uuid.UUID, user_id: uuid.UUID, arguments: dict
) -> dict:
    """Marks the trip as entering the booking phase. This is deliberately just
    a status flip, not a booking integration — Outbound doesn't compare or
    book flights/accommodation yet, this only reflects that the traveler has
    moved on to that part of the journey."""
    trip = await trip_service.get_trip(db, trip_id, user_id)
    try:
        trip = await trip_service.transition_status(db, trip, TripStatus.BOOKING)
    except HTTPException as exc:
        logger.warning(
            "start_booking rejected an invalid status transition",
            extra={
                "trip_id": str(trip.id),
                "from_status": trip.status.value,
                "detail": exc.detail,
            },
        )
        return {"error": exc.detail}
    return {"status": "booking_started", "trip_id": str(trip.id), "trip_status": trip.status.value}


async def _reject_proposal_handler(
    db: AsyncSession, trip_id: uuid.UUID, user_id: uuid.UUID, arguments: dict
) -> dict:
    raw_proposal_id = arguments.get("proposal_id")
    try:
        proposal_id = uuid.UUID(str(raw_proposal_id))
    except (ValueError, TypeError) as exc:
        logger.warning(
            "reject_proposal called with an invalid proposal_id",
            extra={
                "trip_id": str(trip_id),
                "raw_proposal_id": raw_proposal_id,
                "error_type": type(exc).__name__,
            },
        )
        return {"error": f"Invalid proposal_id: {raw_proposal_id!r}"}

    proposal = await trip_proposal_service.reject_proposal(db, trip_id, proposal_id, user_id)
    return {"status": "rejected", "proposal_id": str(proposal.id)}


VERIFY_LOCATION_TOOL = ToolSpec(
    name="verify_location",
    description=(
        "Look up a city, country, or IATA code against the real airport/location "
        "database. Always call this before including any destination or origin in a "
        "proposal — never guess or recall a location from memory. If the query is a "
        "bare country name, this will typically return multiple city matches "
        "(status='ambiguous'); you must ask the user to pick a specific city rather "
        "than choosing one yourself."
    ),
    parameters={
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "A city, country, or IATA code, e.g. 'Lagos', 'Nigeria', or 'LOS'.",
            }
        },
        "required": ["query"],
    },
    handler=_verify_location_handler,
)

STAGE_PROPOSAL_TOOL = ToolSpec(
    name="stage_proposal",
    description=(
        "Save your progress on this trip so far — call this every time you learn "
        "a new field, not just once at the end. This does NOT save anything to "
        "the live trip; it merges into a running draft (only confirm_proposal, "
        "after explicit user confirmation, ever touches the live trip). The "
        "fields you pass here are merged on top of whatever's already staged, so "
        "only include what's new or changed this turn — the trip state given to "
        "you next turn will already reflect the full merged draft, which is your "
        "durable memory of everything gathered so far. Trust it completely; "
        "never re-ask the user for something already shown there. Destinations "
        "must be IATA codes already confirmed via verify_location."
    ),
    parameters={
        "type": "object",
        "properties": {
            "fields": {
                "type": "object",
                "description": "New or changed Trip fields to merge into the draft this turn.",
                "properties": {
                    "name": {"type": "string"},
                    "origin": {"type": "string"},
                    "destinations": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Verified IATA codes only.",
                    },
                    "start_date": {"type": "string", "description": "YYYY-MM-DD"},
                    "end_date": {"type": "string", "description": "YYYY-MM-DD"},
                    "travelers": {"type": "integer"},
                    "budget": {"type": "number"},
                    "currency": {"type": "string", "description": "3-letter ISO code"},
                    "preferences": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Multi-select travel-style tags.",
                    },
                    "itinerary": {
                        "type": "string",
                        "description": (
                            "The user's OWN day-by-day plan, if they have one — a short "
                            "text summary. Only set this if the user actually described "
                            "their own itinerary; leave it out if they want you to draft "
                            "one after confirmation instead."
                        ),
                    },
                },
            },
            "ready_for_review": {
                "type": "boolean",
                "description": (
                    "False (default) while still gathering — this call always saves "
                    "progress either way. Set true only once you've asked about every "
                    "field and the draft is complete; this is what actually shows the "
                    "user a reviewable proposal."
                ),
            },
        },
        "required": ["fields"],
    },
    handler=_stage_proposal_handler,
)

CONFIRM_PROPOSAL_TOOL = ToolSpec(
    name="confirm_proposal",
    description=(
        "Apply a pending proposal's fields to the live trip. Call this ONLY when "
        "the user has just clearly and affirmatively confirmed it (e.g. 'yes', "
        "'confirm', 'looks good, go ahead') — never on your own initiative, and "
        "never for a proposal the user hasn't seen. This is the only way trip "
        "fields actually get saved. If the necessary fields are now complete "
        "and no itinerary was staged, a draft itinerary is generated "
        "automatically as part of this call; a user-provided itinerary is kept "
        "as-is."
    ),
    parameters={
        "type": "object",
        "properties": {
            "proposal_id": {
                "type": "string",
                "description": "The id of the pending proposal being confirmed (see current trip state).",
            }
        },
        "required": ["proposal_id"],
    },
    handler=_confirm_proposal_handler,
)

REJECT_PROPOSAL_TOOL = ToolSpec(
    name="reject_proposal",
    description=(
        "Discard a pending proposal instead of confirming it — call this when the "
        "user wants changes rather than accepting it as-is. After rejecting, ask "
        "what should change and stage a new proposal."
    ),
    parameters={
        "type": "object",
        "properties": {
            "proposal_id": {
                "type": "string",
                "description": "The id of the pending proposal being rejected.",
            }
        },
        "required": ["proposal_id"],
    },
    handler=_reject_proposal_handler,
)

START_BOOKING_TOOL = ToolSpec(
    name="start_booking",
    description=(
        "Move the trip into the booking phase — call this ONLY when the user "
        "explicitly says they're ready to start booking flights, accommodation, "
        "or activities (e.g. 'let's book it', 'I'm ready to book now'). This is "
        "just a status update, not a real booking — Outbound doesn't compare or "
        "book anything yet. Only valid once the trip is in the planning phase; "
        "if it isn't, this will fail and you should explain why."
    ),
    parameters={"type": "object", "properties": {}},
    handler=_start_booking_handler,
)

TRIP_AGENT_TOOLS: list[ToolSpec] = [
    VERIFY_LOCATION_TOOL,
    STAGE_PROPOSAL_TOOL,
    CONFIRM_PROPOSAL_TOOL,
    REJECT_PROPOSAL_TOOL,
    START_BOOKING_TOOL,
]
