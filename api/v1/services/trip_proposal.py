import uuid
from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.v1.models.trip import Trip
from api.v1.models.trip_event import TripEventType
from api.v1.models.trip_proposal import ProposalStatus, TripProposal
from api.v1.schemas.trip import TripUpdateRequest
from api.v1.services.trip import trip_service


class TripProposalService:
    """Stages AI-proposed field changes and performs the deterministic confirm/commit.

    stage_fields() is an append-only staging write — it never touches the live
    Trip row. Only confirm_proposal() does, and only after re-validating the
    proposed fields through the same schema the plain REST PATCH endpoint uses.

    A trip has at most one PENDING proposal at a time. stage_fields() upserts
    into it (merging new fields on top of whatever's already staged) rather
    than always creating a new row — this is what lets the agent durably
    remember fields gathered earlier in a long conversation: the pending
    proposal, re-read fresh from the DB every turn, IS the working memory,
    so it never has to be reconstructed from raw chat text.
    """

    async def stage_fields(
        self, db: AsyncSession, *, trip_id: uuid.UUID, user_id: uuid.UUID, fields: dict
    ) -> TripProposal:
        existing = await self.get_pending_for_trip(db, trip_id)

        if existing is not None:
            existing.proposed_fields = {**existing.proposed_fields, **fields}
            proposal = existing
        else:
            proposal = TripProposal(trip_id=trip_id, user_id=user_id, proposed_fields=fields)
            db.add(proposal)
            await db.flush()

        await trip_service.log_event(
            db,
            trip_id=trip_id,
            user_id=user_id,
            event_type=TripEventType.PROPOSAL_CREATED,
            payload={"proposal_id": str(proposal.id), "fields_added": fields},
        )
        await db.commit()
        await db.refresh(proposal)
        return proposal

    async def get_pending_for_trip(
        self, db: AsyncSession, trip_id: uuid.UUID
    ) -> TripProposal | None:
        """Re-queried fresh on every chat turn so the agent always knows the real,
        current pending proposal — never trusted from conversation memory."""
        stmt = (
            select(TripProposal)
            .where(TripProposal.trip_id == trip_id, TripProposal.status == ProposalStatus.PENDING)
            .order_by(TripProposal.created_at.desc())
        )
        return await db.scalar(stmt)

    async def _get_pending_proposal(
        self, db: AsyncSession, trip_id: uuid.UUID, proposal_id: uuid.UUID, user_id: uuid.UUID
    ) -> TripProposal:
        proposal = await db.get(TripProposal, proposal_id)
        if proposal is None or proposal.user_id != user_id or proposal.trip_id != trip_id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Proposal not found")

        if proposal.expires_at and datetime.now(timezone.utc) > proposal.expires_at:
            proposal.status = ProposalStatus.EXPIRED
            await db.commit()

        if proposal.status != ProposalStatus.PENDING:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"Proposal is '{proposal.status.value}', not pending",
            )
        return proposal

    async def confirm_proposal(
        self, db: AsyncSession, trip_id: uuid.UUID, proposal_id: uuid.UUID, user_id: uuid.UUID
    ) -> Trip:
        proposal = await self._get_pending_proposal(db, trip_id, proposal_id, user_id)
        trip = await trip_service.get_trip(db, proposal.trip_id, user_id)

        # Never trust the AI's proposed_fields blindly, even though they were
        # schema-validated once already before staging — validate again here.
        validated = TripUpdateRequest.model_validate(proposal.proposed_fields)
        trip = await trip_service.update_trip_fields(
            db, trip, validated.model_dump(exclude_unset=True)
        )

        proposal.status = ProposalStatus.CONFIRMED
        await trip_service.log_event(
            db,
            trip_id=trip.id,
            user_id=user_id,
            event_type=TripEventType.PROPOSAL_CONFIRMED,
            payload={"proposal_id": str(proposal.id)},
        )
        await db.commit()
        await db.refresh(trip)
        return trip

    async def reject_proposal(
        self, db: AsyncSession, trip_id: uuid.UUID, proposal_id: uuid.UUID, user_id: uuid.UUID
    ) -> TripProposal:
        proposal = await self._get_pending_proposal(db, trip_id, proposal_id, user_id)
        proposal.status = ProposalStatus.REJECTED

        await trip_service.log_event(
            db,
            trip_id=proposal.trip_id,
            user_id=user_id,
            event_type=TripEventType.PROPOSAL_REJECTED,
            payload={"proposal_id": str(proposal.id)},
        )
        await db.commit()
        await db.refresh(proposal)
        return proposal


trip_proposal_service = TripProposalService()
