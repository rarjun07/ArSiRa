"""Transaction-boundary tests for the generic CRUD API write wrapper."""

from collections.abc import Iterator

import pytest
from fastapi import HTTPException
from pydantic import BaseModel, ValidationError
from sqlalchemy import create_engine, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.write_operations import write_response
from app.db.base import Base
from app.models.content import Experience, Skill
from app.schemas.content import SkillResponse


class SessionAdapter:
    """Small async facade over an isolated synchronous SQLite session."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self.flush_calls = 0
        self.refresh_calls = 0
        self.commit_calls = 0
        self.rollback_calls = 0
        self.fail_flush: Exception | None = None
        self.fail_refresh: Exception | None = None
        self.fail_after_commit = False

    def add(self, record: object) -> None:
        self.session.add(record)

    async def flush(self) -> None:
        self.flush_calls += 1
        if self.fail_flush is not None:
            failure, self.fail_flush = self.fail_flush, None
            raise failure
        self.session.flush()

    async def refresh(self, record: object) -> None:
        self.refresh_calls += 1
        if self.fail_refresh is not None:
            failure, self.fail_refresh = self.fail_refresh, None
            raise failure
        self.session.refresh(record)

    async def delete(self, record: object) -> None:
        self.session.delete(record)

    async def commit(self) -> None:
        self.commit_calls += 1
        self.session.commit()
        if self.fail_after_commit:
            self.fail_after_commit = False
            raise OSError("simulated lost commit acknowledgement")

    async def rollback(self) -> None:
        self.rollback_calls += 1
        self.session.rollback()


@pytest.fixture
def database() -> Iterator[Session]:
    engine = create_engine("sqlite://")
    engine.dialect.type_compiler_instance.visit_JSONB = (  # type: ignore[attr-defined]
        engine.dialect.type_compiler_instance.visit_JSON
    )
    Base.metadata.create_all(engine, tables=[Skill.__table__, Experience.__table__])
    with Session(engine, expire_on_commit=False) as session:
        yield session
    engine.dispose()


def skill_data(name: str) -> dict[str, object]:
    return {"name": name, "category": "language", "display_order": 0}


async def save_skill(adapter: SessionAdapter, name: str):
    from app.repositories.crud import create_record

    return await write_response(
        create_record(adapter, Skill, skill_data(name)),
        adapter,  # type: ignore[arg-type]
        "Skill",
        response_model=SkillResponse,
    )


@pytest.mark.asyncio
async def test_successful_create_update_and_delete(database: Session) -> None:
    from app.repositories.crud import create_record, delete_record, update_record

    adapter = SessionAdapter(database)
    created = await write_response(
        create_record(adapter, Skill, skill_data("Python")),
        adapter,  # type: ignore[arg-type]
        "Skill",
        response_model=SkillResponse,
        status_code=201,
    )
    assert created.status_code == 201
    record = database.scalar(select(Skill).where(Skill.name == "Python"))
    assert record is not None

    updated = await write_response(
        update_record(adapter, record, {"name": "Python 3"}),
        adapter,  # type: ignore[arg-type]
        "Skill",
        response_model=SkillResponse,
    )
    assert updated.status_code == 200
    assert database.scalar(select(Skill.name).where(Skill.id == record.id)) == "Python 3"

    deleted = await write_response(
        delete_record(adapter, record),
        adapter,  # type: ignore[arg-type]
        "Skill",
        status_code=204,
    )
    assert deleted.status_code == 204
    assert database.scalar(select(func.count()).select_from(Skill)) == 0
    assert adapter.commit_calls == 3


@pytest.mark.asyncio
async def test_known_precommit_database_failure_rolls_back_and_session_remains_usable(
    database: Session,
) -> None:
    adapter = SessionAdapter(database)
    adapter.fail_flush = SQLAlchemyError("private database detail")

    with pytest.raises(HTTPException) as error:
        await save_skill(adapter, "Not saved")
    assert error.value.status_code == 503
    assert error.value.detail == "The database operation could not be completed."
    assert adapter.commit_calls == 0
    assert adapter.rollback_calls == 1
    assert database.scalar(select(func.count()).select_from(Skill)) == 0

    await save_skill(adapter, "Saved afterward")
    assert database.scalar(select(func.count()).select_from(Skill)) == 1


@pytest.mark.asyncio
async def test_constraint_violation_is_conflict_and_session_can_continue(database: Session) -> None:
    adapter = SessionAdapter(database)
    await save_skill(adapter, "Unique skill")

    with pytest.raises(HTTPException) as error:
        await save_skill(adapter, "Unique skill")
    assert error.value.status_code == 409
    assert adapter.rollback_calls == 1
    assert database.scalar(select(func.count()).select_from(Skill)) == 1

    await save_skill(adapter, "Another skill")
    assert database.scalar(select(func.count()).select_from(Skill)) == 2


@pytest.mark.asyncio
async def test_refresh_failure_happens_before_commit_and_rolls_back(database: Session) -> None:
    from app.repositories.crud import create_record

    adapter = SessionAdapter(database)
    adapter.fail_refresh = RuntimeError("simulated refresh failure")
    with pytest.raises(RuntimeError, match="simulated refresh failure"):
        await write_response(
            create_record(adapter, Skill, skill_data("Not committed")),
            adapter,  # type: ignore[arg-type]
            "Skill",
            response_model=SkillResponse,
        )

    assert adapter.commit_calls == 0
    assert adapter.rollback_calls == 1
    assert database.scalar(select(func.count()).select_from(Skill)) == 0
    await save_skill(adapter, "Session recovered")


@pytest.mark.asyncio
async def test_commit_acknowledgement_failure_is_uncertain_and_not_retried(database: Session) -> None:
    adapter = SessionAdapter(database)
    adapter.fail_after_commit = True

    with pytest.raises(HTTPException) as error:
        await save_skill(adapter, "Committed but acknowledgement lost")

    assert error.value.status_code == 503
    assert "outcome could not be confirmed" in error.value.detail
    assert adapter.commit_calls == 1
    assert adapter.rollback_calls == 0
    assert database.scalar(select(func.count()).select_from(Skill)) == 1


@pytest.mark.asyncio
async def test_retry_conflict_for_unique_create_but_may_duplicate_nonunique_create(
    database: Session,
) -> None:
    from app.repositories.crud import create_record

    adapter = SessionAdapter(database)
    await save_skill(adapter, "Naturally unique")
    with pytest.raises(HTTPException) as error:
        await save_skill(adapter, "Naturally unique")
    assert error.value.status_code == 409
    assert database.scalar(select(func.count()).select_from(Skill)) == 1

    first_attempt = SessionAdapter(database)
    first_attempt.fail_after_commit = True
    experience = {
        "title": "Engineer",
        "company": "Example",
        "start_date": "2025",
        "highlights": [],
    }
    with pytest.raises(HTTPException) as uncertain:
        await write_response(
            create_record(first_attempt, Experience, experience),
            first_attempt,  # type: ignore[arg-type]
            "Experience",
        )
    assert uncertain.value.status_code == 503
    assert first_attempt.commit_calls == 1

    # A separate client retry is not silently deduplicated for this non-unique model.
    retry = SessionAdapter(database)
    await write_response(
        create_record(retry, Experience, experience),
        retry,  # type: ignore[arg-type]
        "Experience",
    )
    assert database.scalar(select(func.count()).select_from(Experience)) == 2


@pytest.mark.asyncio
async def test_response_validation_failure_prevents_commit(database: Session) -> None:
    from app.repositories.crud import create_record

    class IncompatibleResponse(BaseModel):
        missing_required_field: str

    adapter = SessionAdapter(database)
    with pytest.raises(ValidationError):
        await write_response(
            create_record(adapter, Skill, skill_data("Not serialized")),
            adapter,  # type: ignore[arg-type]
            "Skill",
            response_model=IncompatibleResponse,
        )
    assert adapter.commit_calls == 0
    assert adapter.rollback_calls == 1
    assert database.scalar(select(func.count()).select_from(Skill)) == 0
