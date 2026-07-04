from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

TEST_DB_PATH = Path(__file__).parent / "test.db"


@pytest.fixture(scope="session", autouse=True)
def _configure_env():
    """Point the app at a throwaway sqlite file shared by the async API
    session and the sync worker session, and run Celery tasks eagerly
    (in-process, no broker needed) for the duration of the test suite."""
    from app.config import settings

    if TEST_DB_PATH.exists():
        TEST_DB_PATH.unlink()

    settings.database_url = f"sqlite+aiosqlite:///{TEST_DB_PATH}"
    settings.sync_database_url = f"sqlite:///{TEST_DB_PATH}"
    settings.order_failure_rate = 0.0

    import app.database as database_module

    database_module.engine = create_async_engine(settings.database_url, future=True)
    database_module.AsyncSessionLocal = async_sessionmaker(
        database_module.engine, expire_on_commit=False
    )

    import app.tasks as tasks_module
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    tasks_module.sync_engine = create_engine(settings.sync_database_url, future=True)
    tasks_module.SyncSessionLocal = sessionmaker(bind=tasks_module.sync_engine, expire_on_commit=False)

    from app.celery_app import celery_app
    celery_app.conf.task_always_eager = True
    celery_app.conf.task_eager_propagates = True

    yield

    import asyncio

    asyncio.run(database_module.engine.dispose())
    tasks_module.sync_engine.dispose()

    if TEST_DB_PATH.exists():
        TEST_DB_PATH.unlink()


@pytest_asyncio.fixture
async def client():
    from app.database import Base, engine
    from app.main import app

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)


@pytest_asyncio.fixture
async def auth_client(client):
    await client.post("/auth/register", json={"email": "user@example.com", "password": "password123"})
    res = await client.post(
        "/auth/login",
        data={"username": "user@example.com", "password": "password123"},
    )
    token = res.json()["access_token"]
    client.headers["Authorization"] = f"Bearer {token}"
    return client
