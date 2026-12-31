"""Run from backend with python -B -m scripts.verify_migrations (POSIX, non-root)."""

import asyncio
import os
import pwd
import re
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from unittest.mock import patch

import asyncpg
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import URL
from sqlalchemy.ext.asyncio import create_async_engine

import app.models  # noqa: F401 -- register the same models used by the application
from alembic import command
from app.db.base import Base

BACKEND = Path(__file__).resolve().parents[1]
USER = pwd.getpwuid(os.getuid()).pw_name


@contextmanager
def private_cluster():
    initdb = shutil.which("initdb")
    if os.getuid() == 0 or not initdb:
        raise RuntimeError("Run as a non-root user with PostgreSQL server tools on PATH.")
    binaries = Path(initdb).resolve().parent
    for name in ("pg_ctl", "postgres", "pg_dump"):
        if not os.access(binaries / name, os.X_OK):
            raise RuntimeError(f"Missing PostgreSQL tool: {name}")

    # A short, private (0700) socket directory also avoids system socket path limits.
    root = Path(tempfile.mkdtemp(prefix="arsira-", dir="/tmp")).resolve()
    data = root / "data"
    # This standalone process must not inherit PG*, passfiles or application settings.
    os.environ.clear()
    os.environ.update(HOME=str(root), PATH=os.defpath, LC_ALL="C")
    ctl = [binaries / "pg_ctl", "-D", data, "-w"]
    try:
        subprocess.run(
            [
                binaries / "initdb",
                "-D",
                data,
                "--locale=C",
                "-E",
                "UTF8",
                "--auth-local=trust",
                "--auth-host=reject",
                "--no-sync",
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        subprocess.run(
            [
                *ctl,
                "-l",
                root / "server.log",
                "-o",
                f"-c listen_addresses= -k {root} -p 5432",
                "start",
            ],
            check=True,
        )
        yield root, binaries
    finally:
        if (data / "postmaster.pid").exists():
            subprocess.run([*ctl, "-m", "fast", "stop"], check=True)
        shutil.rmtree(root)


def database_url(root, database):
    return URL.create(
        "postgresql+asyncpg", username=USER, database=database, query={"host": str(root)}
    )


async def connect(root, database):
    return await asyncpg.connect(host=str(root), port=5432, user=USER, database=database)


async def prepare(root):
    conn = await connect(root, "postgres")
    try:
        directory = await conn.fetchval("SHOW data_directory")
        if Path(directory).resolve() != root / "data" or await conn.fetchval(
            "SHOW listen_addresses"
        ):
            raise RuntimeError("Refusing to test outside the private socket-only cluster.")
        print("Private PostgreSQL", await conn.fetchval("SHOW server_version"))
        await conn.execute("CREATE DATABASE initialized")
        await conn.execute("CREATE DATABASE migrated")
    finally:
        await conn.close()


async def initialize(url):
    # Exercise the real initializer without importing settings, .env or admin bootstrap.
    engine = create_async_engine(url)
    session = ModuleType("app.db.session")
    session.engine = engine
    try:
        with patch.dict(sys.modules, {"app.db.session": session}):
            from app.db.init_db import create_database_tables

            await create_database_tables()
    finally:
        await engine.dispose()


def schema_dump(binaries, root, database):
    result = subprocess.run(
        [
            binaries / "pg_dump",
            "-h",
            root,
            "-p",
            "5432",
            "-U",
            USER,
            "-w",
            "--schema-only",
            "--no-owner",
            "--no-privileges",
            "--exclude-table=public.alembic_version",
            database,
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    # Recent pg_dump versions generate a different psql restriction key per dump.
    return normalize_schema_dump(
        [
            line
            for line in result.stdout.splitlines()
            if not line.startswith(("\\restrict ", "\\unrestrict "))
        ]
    )


def _split_table_definitions(body):
    """Split CREATE TABLE items at commas outside nested expressions and strings."""
    definitions = []
    start = 0
    depth = 0
    quote = None
    index = 0
    while index < len(body):
        char = body[index]
        if quote is not None:
            if char == quote:
                if index + 1 < len(body) and body[index + 1] == quote:
                    index += 2
                    continue
                quote = None
        elif char in ("'", '"'):
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth < 0:
                return None
        elif char == "," and depth == 0:
            definitions.append(body[start:index].strip())
            start = index + 1
        index += 1
    if quote is not None or depth != 0:
        return None
    tail = body[start:].strip()
    if tail:
        definitions.append(tail)
    return definitions


def _column_name(definition):
    if re.match(
        r"^(?:CONSTRAINT\b|PRIMARY\s+KEY\b|UNIQUE\b|CHECK\b|FOREIGN\s+KEY\b|EXCLUDE\b)",
        definition,
        re.IGNORECASE,
    ):
        return None
    quoted = re.match(r'^"((?:[^\"]|"")*)"\s+', definition)
    if quoted:
        return quoted.group(1).replace('""', '"')
    plain = re.match(r"^([A-Za-z_][A-Za-z0-9_$]*)\s+", definition)
    return plain.group(1) if plain else False


def normalize_schema_dump(lines):
    """Ignore PostgreSQL's physical column order while retaining schema definitions.

    Only column items inside CREATE TABLE statements are sorted. Their full SQL
    definitions remain intact; constraints retain their relative order, and every
    statement outside those blocks is preserved. A table block with an unrecognized
    item is returned verbatim so the comparison fails closed instead of hiding it.
    """
    normalized = []
    index = 0
    while index < len(lines):
        header = lines[index]
        if not header.startswith("CREATE TABLE ") or not header.rstrip().endswith("("):
            normalized.append(header)
            index += 1
            continue

        end = index + 1
        while end < len(lines) and lines[end].strip() != ");":
            end += 1
        if end == len(lines):
            normalized.append(header)
            index += 1
            continue

        definitions = _split_table_definitions("\n".join(lines[index + 1 : end]))
        if not definitions:
            normalized.extend(lines[index : end + 1])
            index = end + 1
            continue

        columns = []
        constraints = []
        for definition in definitions:
            name = _column_name(definition)
            if name is False:
                break
            if name is None:
                constraints.append(definition)
            else:
                columns.append((name, definition))
        else:
            ordered = [definition for _, definition in sorted(columns)] + constraints
            normalized.append(header)
            normalized.extend(
                f"    {definition}{',' if item < len(ordered) - 1 else ''}"
                for item, definition in enumerate(ordered)
            )
            normalized.append(lines[end])
            index = end + 1
            continue

        normalized.extend(lines[index : end + 1])
        index = end + 1
    return normalized


async def snapshot(root, database, revision, *, seed=False):
    conn = await connect(root, database)
    try:
        rows = await conn.fetch("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        tables = {row["tablename"] for row in rows}
        expected = set(Base.metadata.tables)
        if revision:
            expected.add("alembic_version")
            if await conn.fetchval("SELECT version_num FROM alembic_version") != revision:
                raise AssertionError("Wrong migration revision")
        if tables != expected:
            raise AssertionError(f"Unexpected table difference: {tables ^ expected}")
        if seed:
            await conn.execute("INSERT INTO about (headline, summary) VALUES ('probe', 'retained')")
        row = await conn.fetchrow("SELECT tableoid, * FROM about WHERE headline = 'probe'")
        if not row:
            raise AssertionError("Missing preservation probe")
        return dict(row)
    finally:
        await conn.close()


def verify(root, binaries):
    config = Config(str(BACKEND / "alembic.ini"))
    head = ScriptDirectory.from_config(config).get_current_head()
    if not head:
        raise AssertionError("Expected one Alembic head")
    asyncio.run(prepare(root))

    legacy = database_url(root, "initialized")
    asyncio.run(initialize(legacy))
    expected = schema_dump(binaries, root, "initialized")
    original = asyncio.run(snapshot(root, "initialized", None, seed=True))
    os.environ["ALEMBIC_DATABASE_URL"] = legacy.render_as_string()
    try:
        command.upgrade(config, "head")
    except RuntimeError as error:
        if "Initial migration requires an empty schema" not in str(error):
            raise
    else:
        raise AssertionError("Unversioned schema was accepted")
    if original != asyncio.run(snapshot(root, "initialized", None)) or expected != schema_dump(
        binaries, root, "initialized"
    ):
        raise AssertionError("Unversioned schema or probe changed")
    print("Existing schema refused, unversioned and preserved")

    fresh = database_url(root, "migrated")
    os.environ["ALEMBIC_DATABASE_URL"] = fresh.render_as_string()
    command.upgrade(config, "head")
    command.current(config)
    command.check(config)
    if schema_dump(binaries, root, "migrated") != expected:
        raise AssertionError("Migrated schema differs from the application initializer")
    original = asyncio.run(snapshot(root, "migrated", head, seed=True))
    command.upgrade(config, "head")
    asyncio.run(initialize(fresh))
    if original != asyncio.run(snapshot(root, "migrated", head)) or expected != schema_dump(
        binaries, root, "migrated"
    ):
        raise AssertionError("Repeat upgrade or startup changed schema or probe")
    print("Fresh upgrade, metadata, schema dumps, repeat upgrade and startup verified")


if __name__ == "__main__":
    with private_cluster() as cluster:
        verify(*cluster)
    print("Temporary cluster removed")
