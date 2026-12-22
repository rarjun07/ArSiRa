"""Run reviewed migrations independently of application startup and settings."""

import asyncio
import os

from sqlalchemy import URL, make_url, pool
from sqlalchemy.engine import Connection
from sqlalchemy.exc import ArgumentError
from sqlalchemy.ext.asyncio import create_async_engine

import app.models  # noqa: F401 -- register every mapped table on Base
from alembic import context
from app.db.base import Base

target_metadata = Base.metadata


def local_database_url() -> URL:
    """Only accept an explicit loopback address or absolute Unix socket directory."""
    try:
        url = make_url(os.environ.get("ALEMBIC_DATABASE_URL", ""))
    except (ArgumentError, ValueError):
        raise ValueError("Set ALEMBIC_DATABASE_URL to a valid local PostgreSQL URL.") from None

    socket = url.query.get("host")
    local_socket = (
        url.host is None
        and set(url.query) == {"host"}
        and isinstance(socket, str)
        and socket.startswith("/")
        and "," not in socket
    )
    loopback = url.host in {"127.0.0.1", "::1"} and not url.query
    if (
        url.drivername not in {"postgres", "postgresql", "postgresql+asyncpg"}
        or not url.database
        or not (loopback or local_socket)
    ):
        raise ValueError("ALEMBIC_DATABASE_URL must specify a local PostgreSQL database.")
    return url.set(drivername="postgresql+asyncpg")


def run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        compare_server_default=True,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_online() -> None:
    engine = create_async_engine(
        local_database_url(), poolclass=pool.NullPool, hide_parameters=True
    )
    try:
        async with engine.connect() as connection:
            await connection.run_sync(run_migrations)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    context.configure(
        dialect_name="postgresql", target_metadata=target_metadata, literal_binds=True
    )
    with context.begin_transaction():
        context.run_migrations()
else:
    asyncio.run(run_online())
