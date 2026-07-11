import uuid
from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from api.v1.models.trip import TripStatus


def _validate_date_order(start_date: date | None, end_date: date | None) -> None:
    if start_date and end_date and end_date < start_date:
        raise ValueError("end_date must be on or after start_date")


class TripUpdateRequest(BaseModel):
    """Partial update — status changes go through the dedicated /status endpoint."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    origin: str | None = Field(default=None, max_length=120)
    destinations: list[str] | None = None
    start_date: date | None = None
    end_date: date | None = None
    travelers: int | None = Field(default=None, ge=1)
    budget: Decimal | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    preferences: list[str] | None = None
    # Free-text day-by-day plan the user provided themselves. When set, this is
    # saved as-is — it is NOT run through AI itinerary generation.
    itinerary: str | None = Field(default=None, max_length=4000)

    @model_validator(mode="after")
    def check_date_order(self) -> "TripUpdateRequest":
        _validate_date_order(self.start_date, self.end_date)
        return self


class TripStatusUpdateRequest(BaseModel):
    status: TripStatus


class DestinationResponse(BaseModel):
    iata_code: str
    city: str
    country: str


class TripResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    origin: str | None
    destinations: list[DestinationResponse]
    start_date: date | None
    end_date: date | None
    travelers: int
    budget: Decimal | None
    currency: str
    status: TripStatus
    preferences: list[str]
    itinerary: dict | None
    created_at: datetime
    updated_at: datetime
