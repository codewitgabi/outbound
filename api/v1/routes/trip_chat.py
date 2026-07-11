from typing import Annotated, AsyncGenerator

from fastapi import APIRouter, Depends
from fastapi.sse import EventSourceResponse, ServerSentEvent
from sqlalchemy.ext.asyncio import AsyncSession

from ai.agent.orchestrator import run_trip_chat
from api.database import get_db
from api.v1.dependencies.auth import CurrentUser
from api.v1.schemas.trip_chat import TripChatRequest

ai_chat_router = APIRouter(prefix="/ai", tags=["AI Chat"])


@ai_chat_router.post(
    "/chat",
    response_class=EventSourceResponse,
    summary="AI trip-building chat — streams status/tool events, then a proposal to confirm",
)
async def trip_chat(
    payload: TripChatRequest,
    current_user: CurrentUser,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> AsyncGenerator[ServerSentEvent, None]:
    """Streams Server-Sent Events while the agent gathers trip details.

    Event types: status, tool_call, tool_result, field_suggestion, message,
    proposal, trip_updated, itinerary, error, done. The agent never writes to
    the trip directly — a `proposal` event is only applied once the user
    explicitly confirms it in the conversation itself (e.g. "yes, confirm"),
    which the model reflects by calling its own confirm_proposal tool. There
    is no separate REST endpoint for this.
    """
    async for event in run_trip_chat(db, current_user, payload.trip_id, payload.message):
        yield event
