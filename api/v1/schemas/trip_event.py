import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict

from api.v1.models.trip_event import TripEventType


class TripEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    trip_id: uuid.UUID
    event_type: TripEventType
    payload: dict
    created_at: datetime
