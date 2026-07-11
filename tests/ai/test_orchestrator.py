from unittest.mock import AsyncMock

from sqlalchemy import select

from ai import ai_engine
from ai.agent.orchestrator import run_trip_chat
from ai.tools.schema import AgentTurnResult, ToolCall
from api.v1.models.trip import Trip, TripStatus
from api.v1.models.trip_proposal import ProposalStatus, TripProposal
from api.v1.services.trip import trip_service


async def _collect(agen):
    events = []
    async for event in agen:
        events.append(event)
    return events


async def test_orchestrator_stages_proposal_without_committing_to_trip(
    db_session, test_user, monkeypatch
):
    scripted_results = [
        AgentTurnResult(
            text=None,
            tool_calls=[ToolCall(id="call_1", name="verify_location", arguments={"query": "Nigeria"})],
            provider="gemini",
        ),
        AgentTurnResult(
            text=None,
            tool_calls=[
                ToolCall(
                    id="call_2",
                    name="stage_proposal",
                    arguments={
                        "fields": {"destinations": ["LOS"], "travelers": 2},
                        "ready_for_review": True,
                    },
                )
            ],
            provider="gemini",
        ),
        AgentTurnResult(
            text="I've staged a proposal for a Lagos trip — please review and confirm.",
            tool_calls=[],
            provider="gemini",
        ),
    ]
    mock_generate = AsyncMock(side_effect=scripted_results)
    monkeypatch.setattr(ai_engine, "generate_with_tools", mock_generate)

    events = await _collect(
        run_trip_chat(db_session, test_user, None, "I want to visit Nigeria")
    )

    event_types = [e.event.split(".")[-1] if hasattr(e.event, "split") else e.event for e in events]
    assert "tool_call" in event_types
    assert "tool_result" in event_types
    assert "field_suggestion" in event_types
    assert "proposal" in event_types
    assert "message" in event_types
    assert event_types[-1] == "done"

    # Both tool calls actually dispatched to the right handlers.
    assert mock_generate.call_count == 3
    tool_call_events = [e for e in events if e.event == "tool_call"]
    assert {e.data["name"] for e in tool_call_events} == {"verify_location", "stage_proposal"}

    # A proposal was staged, scoped to the trip this run created — the table
    # isn't otherwise empty (this is a shared dev DB, not a throwaway test DB).
    proposal_event = next(e for e in events if e.event == "proposal")
    trip_id = proposal_event.data["trip_id"]

    proposals = (
        await db_session.execute(select(TripProposal).where(TripProposal.trip_id == trip_id))
    ).scalars().all()
    assert len(proposals) == 1
    assert proposals[0].status == ProposalStatus.PENDING
    assert proposals[0].proposed_fields == {"destinations": ["LOS"], "travelers": 2}

    # ...but the live Trip row was never touched by the chat flow itself.
    trip = await db_session.get(Trip, proposals[0].trip_id)
    assert trip.name == "New trip"
    assert trip.destinations == []
    assert trip.travelers == 1


async def test_orchestrator_emits_error_event_when_ai_unavailable(
    db_session, test_user, monkeypatch
):
    from ai.exceptions import AIEngineError

    mock_generate = AsyncMock(side_effect=AIEngineError("both providers down"))
    monkeypatch.setattr(ai_engine, "generate_with_tools", mock_generate)

    events = await _collect(
        run_trip_chat(db_session, test_user, None, "I want to visit Nigeria")
    )

    event_types = [e.event for e in events]
    assert "error" in event_types
    assert event_types[-1] == "done"


async def test_orchestrator_confirm_tool_commits_trip_and_generates_itinerary(
    db_session, test_user, monkeypatch
):
    import ai.tools.trip_tools as trip_tools_module

    monkeypatch.setattr(
        trip_tools_module,
        "generate_itinerary_summary",
        AsyncMock(return_value="Day 1: arrive. Day 2: explore."),
    )

    # Turn 1: gather + stage a proposal with all necessary fields.
    turn1_results = [
        AgentTurnResult(
            text=None,
            tool_calls=[
                ToolCall(
                    id="call_1",
                    name="stage_proposal",
                    arguments={
                        "fields": {
                            "destinations": ["LOS"],
                            "start_date": "2026-08-01",
                            "end_date": "2026-08-10",
                            "travelers": 2,
                        },
                        "ready_for_review": True,
                    },
                )
            ],
            provider="gemini",
        ),
        AgentTurnResult(text="Here's your proposal — confirm?", tool_calls=[], provider="gemini"),
    ]
    monkeypatch.setattr(ai_engine, "generate_with_tools", AsyncMock(side_effect=turn1_results))

    turn1_events = await _collect(
        run_trip_chat(db_session, test_user, None, "Lagos, Aug 1-10, 2 travelers")
    )
    proposal_event = next(e for e in turn1_events if e.event == "proposal")
    trip_id = proposal_event.data["trip_id"]
    proposal_id = proposal_event.data["proposal_id"]

    # Turn 2: user confirms — the model calls confirm_proposal itself, no REST call.
    turn2_results = [
        AgentTurnResult(
            text=None,
            tool_calls=[
                ToolCall(id="call_2", name="confirm_proposal", arguments={"proposal_id": proposal_id})
            ],
            provider="gemini",
        ),
        AgentTurnResult(text="Confirmed and itinerary drafted!", tool_calls=[], provider="gemini"),
    ]
    monkeypatch.setattr(ai_engine, "generate_with_tools", AsyncMock(side_effect=turn2_results))

    import uuid as uuid_module

    turn2_events = await _collect(
        run_trip_chat(db_session, test_user, uuid_module.UUID(trip_id), "yes, confirm")
    )
    event_types = [e.event for e in turn2_events]
    assert "trip_updated" in event_types
    assert "itinerary" in event_types

    trip = await db_session.get(Trip, uuid_module.UUID(trip_id))
    assert trip.destinations == [{"iata_code": "LOS", "city": "Lagos", "country": "Nigeria"}]
    assert trip.travelers == 2
    assert trip.itinerary == {"summary": "Day 1: arrive. Day 2: explore.", "source": "ai"}
    # Regression: confirming used to leave the trip stuck in draft forever,
    # even once all the key details were actually filled in.
    assert trip.status == TripStatus.PLANNING

    proposal = await db_session.get(TripProposal, uuid_module.UUID(proposal_id))
    assert proposal.status == ProposalStatus.CONFIRMED


async def test_orchestrator_respects_user_provided_itinerary(db_session, test_user, monkeypatch):
    """Regression: confirming used to always overwrite with an AI-generated
    itinerary, discarding whatever day-by-day plan the user actually gave."""
    import uuid as uuid_module

    import ai.tools.trip_tools as trip_tools_module

    generate_mock = AsyncMock(return_value="should never be called")
    monkeypatch.setattr(trip_tools_module, "generate_itinerary_summary", generate_mock)

    turn1_results = [
        AgentTurnResult(
            text=None,
            tool_calls=[
                ToolCall(
                    id="call_1",
                    name="stage_proposal",
                    arguments={
                        "fields": {
                            "destinations": ["LOS"],
                            "start_date": "2026-08-01",
                            "end_date": "2026-08-10",
                            "travelers": 2,
                            "itinerary": "Day 1: rest. Day 2: visit friends.",
                        },
                        "ready_for_review": True,
                    },
                )
            ],
            provider="gemini",
        ),
        AgentTurnResult(text="Here's your proposal — confirm?", tool_calls=[], provider="gemini"),
    ]
    monkeypatch.setattr(ai_engine, "generate_with_tools", AsyncMock(side_effect=turn1_results))

    turn1_events = await _collect(
        run_trip_chat(db_session, test_user, None, "Lagos, Aug 1-10, my own plan")
    )
    proposal_event = next(e for e in turn1_events if e.event == "proposal")
    trip_id = proposal_event.data["trip_id"]
    proposal_id = proposal_event.data["proposal_id"]

    turn2_results = [
        AgentTurnResult(
            text=None,
            tool_calls=[
                ToolCall(id="call_2", name="confirm_proposal", arguments={"proposal_id": proposal_id})
            ],
            provider="gemini",
        ),
        AgentTurnResult(text="Confirmed!", tool_calls=[], provider="gemini"),
    ]
    monkeypatch.setattr(ai_engine, "generate_with_tools", AsyncMock(side_effect=turn2_results))

    turn2_events = await _collect(
        run_trip_chat(db_session, test_user, uuid_module.UUID(trip_id), "yes, confirm")
    )

    generate_mock.assert_not_called()
    assert "itinerary" not in [e.event for e in turn2_events]  # no AI-generated itinerary event

    trip = await db_session.get(Trip, uuid_module.UUID(trip_id))
    assert trip.itinerary == {
        "summary": "Day 1: rest. Day 2: visit friends.",
        "source": "user",
    }


async def test_orchestrator_merges_staged_fields_across_turns(db_session, test_user, monkeypatch):
    """The bug this guards against: without merging, the agent has no durable
    memory of fields gathered in earlier turns and ends up re-asking for them."""
    import uuid as uuid_module

    turn1 = [
        AgentTurnResult(
            text=None,
            tool_calls=[
                ToolCall(
                    id="call_1",
                    name="stage_proposal",
                    arguments={"fields": {"destinations": ["LOS"]}, "ready_for_review": False},
                )
            ],
            provider="gemini",
        ),
        AgentTurnResult(text="Got Lagos. Where are you flying from?", tool_calls=[], provider="gemini"),
    ]
    monkeypatch.setattr(ai_engine, "generate_with_tools", AsyncMock(side_effect=turn1))

    turn1_events = await _collect(run_trip_chat(db_session, test_user, None, "Lagos"))
    trip_id = next(
        e for e in turn1_events if e.event == "status" and e.data.get("state") == "trip_started"
    ).data["detail"]
    trip_id = uuid_module.UUID(trip_id.rsplit(" ", 1)[-1])

    # Second turn only adds travelers — should merge with, not replace, destinations.
    turn2 = [
        AgentTurnResult(
            text=None,
            tool_calls=[
                ToolCall(
                    id="call_2",
                    name="stage_proposal",
                    arguments={"fields": {"travelers": 2}, "ready_for_review": False},
                )
            ],
            provider="gemini",
        ),
        AgentTurnResult(text="Got it, 2 travelers.", tool_calls=[], provider="gemini"),
    ]
    monkeypatch.setattr(ai_engine, "generate_with_tools", AsyncMock(side_effect=turn2))
    await _collect(run_trip_chat(db_session, test_user, trip_id, "Just the two of us"))

    proposals = (
        await db_session.execute(select(TripProposal).where(TripProposal.trip_id == trip_id))
    ).scalars().all()
    assert len(proposals) == 1  # upserted in place, not a second row
    assert proposals[0].proposed_fields == {"destinations": ["LOS"], "travelers": 2}


async def test_orchestrator_reuses_existing_trip(db_session, test_user, monkeypatch):
    from api.v1.services.trip import trip_service

    trip = await trip_service.create_draft_trip(db_session, test_user.id)

    mock_generate = AsyncMock(
        return_value=AgentTurnResult(text="Got it.", tool_calls=[], provider="gemini")
    )
    monkeypatch.setattr(ai_engine, "generate_with_tools", mock_generate)

    events = await _collect(
        run_trip_chat(db_session, test_user, trip.id, "Just checking in")
    )

    status_events = [e for e in events if e.event == "status"]
    assert not any(e.data.get("state") == "trip_started" for e in status_events)


async def test_orchestrator_start_booking_transitions_from_planning(
    db_session, test_user, monkeypatch
):
    trip = await trip_service.create_draft_trip(db_session, test_user.id)
    trip = await trip_service.transition_status(db_session, trip, TripStatus.PLANNING)

    mock_generate = AsyncMock(
        side_effect=[
            AgentTurnResult(
                text=None,
                tool_calls=[ToolCall(id="call_1", name="start_booking", arguments={})],
                provider="gemini",
            ),
            AgentTurnResult(text="Marked as ready for booking!", tool_calls=[], provider="gemini"),
        ]
    )
    monkeypatch.setattr(ai_engine, "generate_with_tools", mock_generate)

    events = await _collect(
        run_trip_chat(db_session, test_user, trip.id, "Let's start booking now")
    )
    trip_updated_events = [e for e in events if e.event == "trip_updated"]
    assert len(trip_updated_events) == 1
    assert trip_updated_events[0].data["trip_status"] == "booking"

    await db_session.refresh(trip)
    assert trip.status == TripStatus.BOOKING


async def test_orchestrator_start_booking_fails_gracefully_when_not_planning(
    db_session, test_user, monkeypatch
):
    trip = await trip_service.create_draft_trip(db_session, test_user.id)  # still draft

    mock_generate = AsyncMock(
        side_effect=[
            AgentTurnResult(
                text=None,
                tool_calls=[ToolCall(id="call_1", name="start_booking", arguments={})],
                provider="gemini",
            ),
            AgentTurnResult(
                text="You'll need to finish planning first.", tool_calls=[], provider="gemini"
            ),
        ]
    )
    monkeypatch.setattr(ai_engine, "generate_with_tools", mock_generate)

    events = await _collect(
        run_trip_chat(db_session, test_user, trip.id, "Let's start booking now")
    )
    tool_result = next(e for e in events if e.event == "tool_result")
    assert "error" in tool_result.data["result"]
    assert not any(e.event == "trip_updated" for e in events)

    await db_session.refresh(trip)
    assert trip.status == TripStatus.DRAFT
