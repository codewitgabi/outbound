import uuid
from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.v1.models.token_blocklist import TokenBlocklist
from api.v1.models.user import User
from api.v1.schemas.auth import LoginRequest, SignupRequest
from api.v1.utils.jwt_tokens import create_access_token, decode_token
from api.v1.utils.security import hash_password, verify_password


class AuthService:
    async def signup(self, db: AsyncSession, payload: SignupRequest) -> User:
        existing_user = await db.scalar(select(User).where(User.email == payload.email))
        if existing_user is not None:
            raise HTTPException(
                status.HTTP_409_CONFLICT, "A user with this email already exists"
            )

        user = User(
            email=payload.email, hashed_password=hash_password(payload.password)
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
        return user

    async def authenticate(self, db: AsyncSession, payload: LoginRequest) -> User:
        invalid_credentials = HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Invalid email or password"
        )

        user = await db.scalar(select(User).where(User.email == payload.email))
        if user is None or not verify_password(payload.password, user.hashed_password):
            raise invalid_credentials

        return user

    def issue_access_token(self, user: User) -> str:
        return create_access_token({"sub": str(user.id)})

    async def is_token_revoked(self, db: AsyncSession, jti: str) -> bool:
        revoked = await db.scalar(
            select(TokenBlocklist).where(TokenBlocklist.jti == jti)
        )
        return revoked is not None

    async def revoke_token(self, db: AsyncSession, token: str) -> None:
        payload = decode_token(token)
        db.add(
            TokenBlocklist(
                jti=payload["jti"],
                user_id=uuid.UUID(payload["sub"]),
                expires_at=datetime.fromtimestamp(payload["exp"], tz=timezone.utc),
            )
        )
        await db.commit()


auth_service = AuthService()
