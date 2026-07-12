import uuid
from datetime import date
from typing import AsyncGenerator

from fastapi.sse import ServerSentEvent
from sqlalchemy.ext.asyncio import AsyncSession

from ai import AIEngineError, ai_engine
from ai.agent.prompts import CURRENT_TRIP_AGENT_SYSTEM_PROMPT
from ai.tools import TRIP_AGENT_TOOLS
from api.v1.models.trip import Trip
from api.v1.models.trip_event import TripEventType
from api.v1.models.user import User
from api.v1.services.trip import trip_service
from api.v1.services.trip_proposal import trip_proposal_service
from api.v1.utils.logger import get_logger

logger = get_logger("orchestrator")

MAX_TOOL_ITERATIONS = 6

_TOOL_HANDLERS = {tool.name: tool.handler for tool in TRIP_AGENT_TOOLS}


def _sse(event: str, data: dict) -> ServerSentEvent:
    return ServerSentEvent(event=event, data=data)


async def _trip_state_summary(db: AsyncSession, trip: Trip) -> str:
    # Re-injected fresh on every call rather than trusted from prior turns —
    # guard.txt: don't trust the model to "remember" state across turns.
    # The model has no built-in notion of "today" — without this, it can't
    # resolve "next Friday" / "in two weeks" / "this summer" into real dates
    # and would have to make the user spell out an exact ISO date instead.
    today = date.today()
    summary = (
        f"Today's date is {today.isoformat()} ({today.strftime('%A')}).\n\n"
        "Current known trip fields (source of truth, not what the user said "
        f"earlier): name={trip.name!r}, origin={trip.origin!r}, "
        f"destinations={trip.destinations!r}, start_date={trip.start_date}, "
        f"end_date={trip.end_date}, travelers={trip.travelers}, budget={trip.budget}, "
        f"currency={trip.currency!r}, preferences={trip.preferences!r}, "
        f"status={trip.status.value!r}, itinerary_generated={bool(trip.itinerary)}."
    )

    pending = await trip_proposal_service.get_pending_for_trip(db, trip.id)
    if pending:
        summary += (
            f"\n\nDraft in progress (proposal_id={pending.id}) — everything gathered "
            f"so far, across this entire conversation: {pending.proposed_fields}. "
            "This is complete and authoritative — do NOT re-ask the user for "
            "anything already present here, and do NOT re-run verify_location for "
            "a destination/origin already resolved here. Only ask about fields "
            "that are genuinely absent from this dict. If the user just gave you "
            "new or corrected information, call stage_proposal with only what's "
            "new/changed — it merges automatically. If the user just confirmed "
            "this draft is ready, call confirm_proposal with this exact "
            "proposal_id. If they want something changed, call reject_proposal "
            "with this id only if they want to discard it entirely — for a small "
            "correction, just stage_proposal the corrected field instead."
        )
    else:
        summary += "\n\nNo draft started yet — nothing has been gathered."

    return summary


async def run_trip_chat(
    db: AsyncSession, user: User, trip_id: uuid.UUID | None, message: str
) -> AsyncGenerator[ServerSentEvent, None]:
    if trip_id is None:
        trip = await trip_service.create_draft_trip(db, user.id)
        yield _sse(
            "status", {"state": "trip_started", "detail": f"Started trip {trip.id}"}
        )
    else:
        trip = await trip_service.get_trip(db, trip_id, user.id)

    yield _sse("status", {"state": "thinking", "detail": "Reading your message..."})

    await trip_service.log_event(
        db,
        trip_id=trip.id,
        user_id=user.id,
        event_type=TripEventType.CHAT_MESSAGE,
        payload={"role": "user", "content": message},
    )
    await db.commit()

    # The *relevant slice* — recent turns only, not the full history — per guard.txt.
    recent_turns = await trip_service.get_recent_chat_turns(db, trip.id)
    history: list[dict] = [
        {"role": t["role"], "content": t["content"]} for t in recent_turns
    ]

    proposal_staged: dict | None = None
    proposal_confirmed: dict | None = None
    trip_status_changed: str | None = None
    final_text: str | None = None

    for iteration in range(MAX_TOOL_ITERATIONS):
        yield _sse(
            "status", {"state": "calling_model", "detail": f"Step {iteration + 1}"}
        )
        # Rebuilt every iteration — a confirm/reject tool call earlier in this
        # same loop changes trip/proposal state, and the model must see that
        # before deciding what to do next (guard.txt: re-inject state, don't
        # trust the model to remember it mid-conversation).
        system_instruction = (
            f"{CURRENT_TRIP_AGENT_SYSTEM_PROMPT}\n\n{await _trip_state_summary(db, trip)}"
        )
        try:
            result = await ai_engine.generate_with_tools(
                history, TRIP_AGENT_TOOLS, system_instruction=system_instruction
            )
        except AIEngineError as exc:
            # Root cause (which provider failed and why) is already logged
            # inside ai_engine itself — this adds the trip/user correlation
            # that log site can't see.
            logger.error(
                "Chat turn aborted — both AI providers unavailable",
                extra={
                    "trip_id": str(trip.id),
                    "user_id": str(user.id),
                    "iteration": iteration + 1,
                    "error_message": str(exc),
                },
                exc_info=True,
            )
            yield _sse("error", {"code": "ai_unavailable", "message": str(exc)})
            yield _sse("done", {})
            return

        if not result.tool_calls:
            final_text = result.text or ""
            break

        history.append(
            {
                "role": "assistant",
                "content": result.text,
                "tool_calls": [
                    {"id": tc.id, "name": tc.name, "arguments": tc.arguments}
                    for tc in result.tool_calls
                ],
            }
        )

        for tc in result.tool_calls:
            yield _sse(
                "tool_call", {"id": tc.id, "name": tc.name, "arguments": tc.arguments}
            )

            if tc.name == "verify_location":
                yield _sse(
                    "status",
                    {
                        "state": "verifying_location",
                        "detail": str(tc.arguments.get("query", "")),
                    },
                )

            handler = _TOOL_HANDLERS.get(tc.name)
            if handler is None:
                tool_output = {"error": f"Unknown tool: {tc.name}"}
            else:
                try:
                    tool_output = await handler(db, trip.id, user.id, tc.arguments)
                except (
                    Exception
                ) as exc:  # noqa: BLE001 — a tool failure must not crash the loop
                    logger.error(
                        "Tool handler raised — this is the actual failure point, "
                        "not just the model's tool_result view of it",
                        extra={
                            "trip_id": str(trip.id),
                            "user_id": str(user.id),
                            "tool_name": tc.name,
                            "tool_arguments": tc.arguments,
                            "error_type": type(exc).__name__,
                            "error_message": str(exc),
                        },
                        exc_info=True,
                    )
                    tool_output = {"error": str(exc)}

            await trip_service.log_event(
                db,
                trip_id=trip.id,
                user_id=user.id,
                event_type=TripEventType.AI_TOOL_CALL,
                payload={
                    "tool_name": tc.name,
                    "arguments": tc.arguments,
                    "result": tool_output,
                    "provider": result.provider,
                },
            )
            await db.commit()

            yield _sse(
                "tool_result", {"id": tc.id, "name": tc.name, "result": tool_output}
            )

            if (
                tc.name == "verify_location"
                and tool_output.get("status") == "ambiguous"
            ):
                yield _sse(
                    "field_suggestion",
                    {
                        "field": "destinations",
                        "select": "single",
                        "options": [
                            {
                                "value": m["iata_code"],
                                "label": f"{m['city']}, {m['country']}",
                            }
                            for m in tool_output["matches"]
                        ],
                    },
                )

            if (
                tc.name == "stage_proposal"
                and tool_output.get("status") == "staged"
                and tool_output.get("ready_for_review")
            ):
                proposal_staged = tool_output

            if tc.name == "confirm_proposal" and tool_output.get("status") == "confirmed":
                proposal_confirmed = tool_output
                proposal_staged = None

            if tc.name == "reject_proposal" and tool_output.get("status") == "rejected":
                proposal_staged = None

            if tc.name == "start_booking" and tool_output.get("status") == "booking_started":
                trip_status_changed = tool_output["trip_status"]

            history.append(
                {
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "name": tc.name,
                    "content": tool_output,
                }
            )
    else:
        final_text = (
            "I wasn't able to finish gathering everything in this turn — "
            "could you confirm what you'd like next?"
        )

    if final_text:
        await trip_service.log_event(
            db,
            trip_id=trip.id,
            user_id=user.id,
            event_type=TripEventType.CHAT_MESSAGE,
            payload={"role": "assistant", "content": final_text},
        )
        await db.commit()
        yield _sse("message", {"text": final_text, "trip_id": str(trip.id)})

    if proposal_staged:
        yield _sse(
            "status",
            {
                "state": "proposing",
                "detail": "Preparing your trip proposal for review...",
            },
        )
        yield _sse(
            "proposal",
            {
                "proposal_id": proposal_staged["proposal_id"],
                "trip_id": str(trip.id),
                "proposed_fields": proposal_staged["fields"],
            },
        )

    if proposal_confirmed:
        yield _sse(
            "trip_updated",
            {"trip_id": str(trip.id), "trip_status": proposal_confirmed["trip_status"]},
        )
        if proposal_confirmed.get("itinerary_generated"):
            yield _sse(
                "itinerary",
                {
                    "trip_id": str(trip.id),
                    "summary": proposal_confirmed["itinerary_summary"],
                },
            )

    if trip_status_changed:
        yield _sse("trip_updated", {"trip_id": str(trip.id), "trip_status": trip_status_changed})

    yield _sse("done", {})
