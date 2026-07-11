import uuid

from sqlalchemy import String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from api.database import Base


class Location(Base):
    """Offline IATA airport reference table used to verify user-supplied destinations."""

    __tablename__ = "locations"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    iata_code: Mapped[str] = mapped_column(String(3), unique=True, nullable=False)
    city: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    country: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    region: Mapped[str | None] = mapped_column(String(120), nullable=True)
