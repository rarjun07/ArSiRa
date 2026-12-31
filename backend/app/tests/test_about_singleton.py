"""PostgreSQL integration coverage for the About singleton migration and race."""

import asyncio
import os
from unittest.mock import patch

import asyncpg
import pytest
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from alembic import command
from app.api.dependencies.auth import get_current_admin_user
from app.db.session import get_db_session
from app.main import create_app
from app.models.content import About
from scripts.verify_migrations import BACKEND, connect, database_url, prepare, private_cluster

BASELINE = "0004_rate_limit_window_identity"
HEAD = "0005_about_singleton"


@pytest.fixture(scope="module")
def postgres():
    with patch.dict(os.environ), private_cluster() as (root, binaries):
        asyncio.run(prepare(root))
        yield root, binaries


async def create_database_async(root: str, name: str) -> None:
    connection = await connect(root, "postgres")
    try:
        await connection.execute(f'CREATE DATABASE "{name}"')
    finally:
        await connection.close()


def create_database(root: str, name: str) -> None:
    asyncio.run(create_database_async(root, name))


def upgrade(root: str, database: str, revision: str) -> None:
    config = Config(str(BACKEND / "alembic.ini"))
    url = database_url(root, database)
    with patch.dict(os.environ, ALEMBIC_DATABASE_URL=url.render_as_string()):
        command.upgrade(config, revision)


def test_migration_refuses_duplicates_without_changing_data_or_revision(postgres) -> None:
    root, _binaries = postgres
    database = "about_duplicate_migration"
    create_database(root, database)
    upgrade(root, database, BASELINE)

    async def insert_duplicates() -> None:
        connection = await connect(root, database)
        try:
            await connection.execute(
                "INSERT INTO about (headline, summary) VALUES ('First', 'Keep one'), "
                "('Second', 'Keep two')"
            )
        finally:
            await connection.close()

    asyncio.run(insert_duplicates())
    config = Config(str(BACKEND / "alembic.ini"))
    url = database_url(root, database)
    with (
        patch.dict(os.environ, ALEMBIC_DATABASE_URL=url.render_as_string()),
        pytest.raises(RuntimeError, match="found 2 existing records"),
    ):
        command.upgrade(config, "head")

    async def verify_unchanged() -> None:
        connection = await connect(root, database)
        try:
            rows = await connection.fetch("SELECT id, headline, summary FROM about ORDER BY id")
            revision = await connection.fetchval("SELECT version_num FROM alembic_version")
            singleton_column = await connection.fetchval(
                "SELECT count(*) FROM information_schema.columns "
                "WHERE table_schema='public' AND table_name='about' "
                "AND column_name='singleton_key'"
            )
            assert [(row["headline"], row["summary"]) for row in rows] == [
                ("First", "Keep one"),
                ("Second", "Keep two"),
            ]
            assert revision == BASELINE
            assert singleton_column == 0
        finally:
            await connection.close()

    asyncio.run(verify_unchanged())


def test_migration_preserves_single_about_and_database_rejects_duplicate(postgres) -> None:
    root, _binaries = postgres
    database = "about_singleton_constraint"
    create_database(root, database)
    upgrade(root, database, BASELINE)

    async def insert_existing() -> None:
        connection = await connect(root, database)
        try:
            await connection.execute(
                "INSERT INTO about (headline, summary) VALUES ('Original', 'Preserved text')"
            )
        finally:
            await connection.close()

    asyncio.run(insert_existing())
    upgrade(root, database, "head")

    async def verify_and_insert_duplicate() -> None:
        connection = await connect(root, database)
        try:
            row = await connection.fetchrow(
                "SELECT headline, summary, singleton_key FROM about"
            )
            assert dict(row) == {
                "headline": "Original",
                "summary": "Preserved text",
                "singleton_key": 1,
            }
            with pytest.raises(asyncpg.UniqueViolationError):
                await connection.execute(
                    "INSERT INTO about (headline, summary) VALUES ('Second', 'Rejected')"
                )
            assert await connection.fetchval("SELECT count(*) FROM about") == 1
        finally:
            await connection.close()

    asyncio.run(verify_and_insert_duplicate())


async def test_concurrent_initial_about_requests_have_one_winner(postgres) -> None:
    root, _binaries = postgres
    database = "about_concurrent_creation"
    await create_database_async(root, database)
    await asyncio.to_thread(upgrade, root, database, "head")
    url = database_url(root, database)
    engine = create_async_engine(url)
    about_reads = asyncio.Barrier(2)

    class CoordinatedSession(AsyncSession):
        async def execute(self, statement, *args, **kwargs):
            result = await super().execute(statement, *args, **kwargs)
            if any(item.get("entity") is About for item in getattr(statement, "column_descriptions", [])):
                await about_reads.wait()
            return result

    factory = async_sessionmaker(engine, class_=CoordinatedSession, expire_on_commit=False)
    app = create_app()

    async def database_dependency():
        async with factory() as session:
            yield session

    async def admin_dependency():
        return object()

    app.dependency_overrides[get_db_session] = database_dependency
    app.dependency_overrides[get_current_admin_user] = admin_dependency
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://about-test"
        ) as client:
            responses = await asyncio.gather(
                client.put(
                    "/api/v1/about",
                    json={"headline": "First", "summary": "First request."},
                ),
                client.put(
                    "/api/v1/about",
                    json={"headline": "Second", "summary": "Second request."},
                ),
            )
        assert sorted(response.status_code for response in responses) == [200, 409]
        async with engine.connect() as connection:
            count = await connection.scalar(select(func.count()).select_from(About))
            assert count == 1
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()
