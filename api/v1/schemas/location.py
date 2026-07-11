from pydantic import BaseModel, ConfigDict


class LocationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    iata_code: str
    city: str
    country: str
    region: str | None = None
