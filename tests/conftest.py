import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from api.database import engine, get_db
from api.v1.models.user import User
from api.v1.utils.security import hash_password
from main import app

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def db_session():
    """Real-DB session wrapped in a rolled-back transaction — full test isolation
    without a separate test database, using SQLAlchemy's SAVEPOINT-join pattern
    (app code's own db.commit() calls only release a savepoint, never the outer
    transaction, so nothing written during a test survives it)."""
    async with engine.connect() as conn:
        await conn.begin()
        session = AsyncSession(
            bind=conn,
            join_transaction_mode="create_savepoint",
            expire_on_commit=False,
        )
        try:
            yield session
        finally:
            await session.close()
            await conn.rollback()


@pytest_asyncio.fixture
async def test_user(db_session: AsyncSession) -> User:
    user = User(
        email=f"test_{uuid.uuid4().hex[:12]}@example.com",
        hashed_password=hash_password("testpass123"),
    )
    db_session.add(user)
    await db_session.flush()
    await db_session.refresh(user)
    return user


@pytest_asyncio.fixture
async def client(db_session: AsyncSession):
    """httpx.AsyncClient over ASGITransport — runs the app in-process on the
    same event loop as the test, unlike TestClient's separate thread/portal
    (which would bind our db_session's asyncpg connection to a different
    event loop and break)."""

    async def _override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
            yield ac
    finally:
        app.dependency_overrides.pop(get_db, None)
