import enum
import uuid
from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Uuid, func
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column

from api.database import Base


class TripEventType(str, enum.Enum):
    STATUS_CHANGED = "status_changed"
    FIELDS_UPDATED = "fields_updated"
    PROPOSAL_CREATED = "proposal_created"
    PROPOSAL_CONFIRMED = "proposal_confirmed"
    PROPOSAL_REJECTED = "proposal_rejected"
    AI_TOOL_CALL = "ai_tool_call"
    CHAT_MESSAGE = "chat_message"


class TripEvent(Base):
    """Audit trail for Trip lifecycle changes and AI tool-call activity.

    Doubles as the tool-call log guard.txt requires: for AI_TOOL_CALL rows,
    payload holds {tool_name, arguments, result, provider}.
    """

    __tablename__ = "trip_events"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    trip_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("trips.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    event_type: Mapped[TripEventType] = mapped_column(
        SAEnum(TripEventType, name="trip_event_type"), nullable=False
    )
    payload: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
