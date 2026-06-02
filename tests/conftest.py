import os

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import check_database_connection, engine

os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+asyncpg://test:test@localhost:5432/test",
)


@pytest.fixture
async def db_session():
    if not await check_database_connection():
        pytest.skip("PostgreSQL unavailable")

    async with engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(bind=connection, expire_on_commit=False)
        try:
            yield session
        finally:
            await session.close()
            await transaction.rollback()
