"""PostgreSQL integration coverage for ambiguous commit acknowledgements."""

import asyncio
import os
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api.write_operations import write_response
from app.models.content import Skill
from app.repositories.crud import create_record
from scripts.verify_migrations import connect, database_url, prepare, private_cluster


@pytest.fixture(scope="module")
def postgres_url():
    with patch.dict(os.environ), private_cluster() as (root, _binaries):
        asyncio.run(prepare(root))
        database_name = "crud_commit_uncertainty"

        async def create_database() -> None:
            connection = await connect(root, "postgres")
            try:
                await connection.execute(f'CREATE DATABASE "{database_name}"')
            finally:
                await connection.close()

        asyncio.run(create_database())
        yield database_url(root, database_name).render_as_string()


@pytest.mark.asyncio
async def test_postgres_commit_acknowledgement_loss_is_not_retried(postgres_url: str) -> None:
    engine = create_async_engine(postgres_url, hide_parameters=True)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Skill.__table__.create)

        async with sessions() as session:
            original_commit = session.commit
            commit_calls = 0

            async def commit_then_lose_acknowledgement() -> None:
                nonlocal commit_calls
                commit_calls += 1
                await original_commit()
                raise OSError("simulated lost commit acknowledgement")

            session.commit = commit_then_lose_acknowledgement  # type: ignore[method-assign]
            with pytest.raises(HTTPException) as error:
                await write_response(
                    create_record(
                        session,
                        Skill,
                        {"name": "Committed skill", "category": "test"},
                    ),
                    session,
                    "Skill",
                )
            assert error.value.status_code == 503
            assert commit_calls == 1

        async with sessions() as verification_session:
            count = await verification_session.scalar(select(func.count()).select_from(Skill))
            assert count == 1
    finally:
        await engine.dispose()
