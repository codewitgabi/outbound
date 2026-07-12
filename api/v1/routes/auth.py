from typing import Annotated

from fastapi import APIRouter, Depends, status
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.ext.asyncio import AsyncSession

from api.database import get_db
from api.response import SuccessResponse, success_response
from api.v1.dependencies.auth import CurrentUser, bearer_scheme
from api.v1.schemas.auth import LoginRequest, SignupRequest, TokenResponse, UserResponse
from api.v1.services.auth import auth_service

auth_router = APIRouter(prefix="/auth", tags=["Auth"])


@auth_router.post(
    "/signup",
    status_code=status.HTTP_201_CREATED,
    response_model=SuccessResponse[UserResponse],
    responses={409: {"description": "A user with this email already exists"}},
    summary="Create an account with an email and password",
)
async def signup(payload: SignupRequest, db: Annotated[AsyncSession, Depends(get_db)]):
    user = await auth_service.signup(db, payload)
    return success_response(
        message="Account created successfully",
        status_code=status.HTTP_201_CREATED,
        data=UserResponse.model_validate(user).model_dump(mode="json"),
    )


@auth_router.post(
    "/login",
    response_model=SuccessResponse[TokenResponse],
    responses={401: {"description": "Invalid email or password"}},
    summary="Exchange email/password for a bearer access token",
)
async def login(payload: LoginRequest, db: Annotated[AsyncSession, Depends(get_db)]):
    user = await auth_service.authenticate(db, payload)
    access_token = auth_service.issue_access_token(user)
    return success_response(
        message="Login successful",
        data=TokenResponse(access_token=access_token).model_dump(),
    )


@auth_router.post(
    "/logout",
    response_model=SuccessResponse[None],
    responses={401: {"description": "Missing, invalid, or already-revoked access token"}},
    summary="Revoke the caller's current access token",
)
async def logout(
    current_user: CurrentUser,
    db: Annotated[AsyncSession, Depends(get_db)],
    credentials: Annotated[HTTPAuthorizationCredentials, Depends(bearer_scheme)],
):
    await auth_service.revoke_token(db, credentials.credentials)
    return success_response(message="Logged out successfully")
