import uuid
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from api.database import get_db
from api.v1.models.user import User
from api.v1.services.auth import auth_service
from api.v1.utils.jwt_tokens import decode_token
from api.v1.utils.logger import get_logger

logger = get_logger("auth_dependency")

# HTTPBearer (not OAuth2PasswordBearer) so Swagger's "Authorize" dialog just
# asks for the bearer token itself — no username/password/client_id form,
# since we don't implement the OAuth2 password grant those fields imply.
bearer_scheme = HTTPBearer(scheme_name="BearerAuth", description="Paste your access token.")


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials, Depends(bearer_scheme)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> User:
    token = credentials.credentials
    credentials_error = HTTPException(
        status.HTTP_401_UNAUTHORIZED,
        "Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )

    # The central exception handler logs every HTTPException that reaches it,
    # but only with the generic "Could not validate credentials" message —
    # the specific reason below would otherwise be lost. Logged here instead
    # so failures are actually distinguishable (expired vs malformed vs
    # revoked vs deleted user), not just a single opaque 401.
    try:
        payload = decode_token(token)
    except jwt.PyJWTError as exc:
        logger.warning(
            "Rejected access token: token decode failed",
            extra={"error_type": type(exc).__name__, "error_message": str(exc)},
        )
        raise credentials_error

    if payload.get("type") != "access":
        logger.warning(
            "Rejected access token: wrong token type",
            extra={"token_type": payload.get("type")},
        )
        raise credentials_error

    try:
        user_id = uuid.UUID(payload.get("sub", ""))
    except ValueError as exc:
        logger.warning(
            "Rejected access token: malformed subject claim",
            extra={"error_message": str(exc)},
        )
        raise credentials_error

    if await auth_service.is_token_revoked(db, payload["jti"]):
        logger.warning(
            "Rejected access token: token has been revoked",
            extra={"user_id": str(user_id), "jti": payload["jti"]},
        )
        raise credentials_error

    user = await db.get(User, user_id)
    if user is None:
        logger.warning(
            "Rejected access token: subject user no longer exists",
            extra={"user_id": str(user_id)},
        )
        raise credentials_error

    return user


CurrentUser = Annotated[User, Depends(get_current_user)]
