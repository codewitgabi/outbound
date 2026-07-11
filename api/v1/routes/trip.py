import uuid
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from api.database import get_db
from api.response import SuccessResponse, success_response
from api.v1.dependencies.auth import CurrentUser
from api.v1.schemas.trip import TripResponse, TripStatusUpdateRequest, TripUpdateRequest
from api.v1.services.trip import trip_service

trip_router = APIRouter(prefix="/trips", tags=["Trips"])


@trip_router.get(
    "",
    response_model=SuccessResponse[list[TripResponse]],
    summary="List the caller's trips",
)
async def list_trips(
    current_user: CurrentUser, db: Annotated[AsyncSession, Depends(get_db)]
):
    trips = await trip_service.list_trips(db, current_user.id)
    return success_response(
        message="Trips retrieved successfully",
        data=[TripResponse.model_validate(t).model_dump(mode="json") for t in trips],
    )


@trip_router.get(
    "/{trip_id}",
    response_model=SuccessResponse[TripResponse],
    responses={404: {"description": "Trip not found"}},
    summary="Get a single trip",
)
async def get_trip(
    trip_id: uuid.UUID,
    current_user: CurrentUser,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    trip = await trip_service.get_trip(db, trip_id, current_user.id)
    return success_response(
        message="Trip retrieved successfully",
        data=TripResponse.model_validate(trip).model_dump(mode="json"),
    )


@trip_router.patch(
    "/{trip_id}",
    response_model=SuccessResponse[TripResponse],
    responses={404: {"description": "Trip not found"}, 422: {"description": "Invalid field values"}},
    summary="Update trip fields (not status — see /trips/{trip_id}/status)",
)
async def update_trip(
    trip_id: uuid.UUID,
    payload: TripUpdateRequest,
    current_user: CurrentUser,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    trip = await trip_service.get_trip(db, trip_id, current_user.id)
    trip = await trip_service.update_trip_fields(
        db, trip, payload.model_dump(exclude_unset=True)
    )
    return success_response(
        message="Trip updated successfully",
        data=TripResponse.model_validate(trip).model_dump(mode="json"),
    )


@trip_router.post(
    "/{trip_id}/status",
    response_model=SuccessResponse[TripResponse],
    responses={
        404: {"description": "Trip not found"},
        409: {"description": "Invalid status transition"},
    },
    summary="Transition a trip to a new lifecycle status",
)
async def update_trip_status(
    trip_id: uuid.UUID,
    payload: TripStatusUpdateRequest,
    current_user: CurrentUser,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    trip = await trip_service.get_trip(db, trip_id, current_user.id)
    trip = await trip_service.transition_status(db, trip, payload.status)
    return success_response(
        message="Trip status updated successfully",
        data=TripResponse.model_validate(trip).model_dump(mode="json"),
    )


@trip_router.delete(
    "/{trip_id}",
    response_model=SuccessResponse[None],
    responses={404: {"description": "Trip not found"}},
    summary="Delete a trip",
)
async def delete_trip(
    trip_id: uuid.UUID,
    current_user: CurrentUser,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    trip = await trip_service.get_trip(db, trip_id, current_user.id)
    await trip_service.delete_trip(db, trip)
    return success_response(message="Trip deleted successfully")
