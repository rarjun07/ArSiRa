from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from secrets import token_bytes, token_urlsafe
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.core.security import create_login_tokens, create_refresh_token
from app.db.base import Base
from app.db.session import get_db_session
from app.main import create_app
from app.models import AuthSession, content
from app.models.user import User


@pytest.fixture
def database() -> Iterator[Session]:
    # Execute real SQL in isolation. Only this SQLite engine maps PostgreSQL JSONB to JSON.
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    compiler = engine.dialect.type_compiler_instance
    compiler.visit_JSONB = compiler.visit_JSON
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        for key, active, admin in [(1, True, True), (2, True, False), (3, False, True)]:
            db.add(
                User(
                    id=key,
                    username=f"user{key}",
                    email=f"user{key}@example.com",
                    hashed_password=token_urlsafe(32),
                    is_active=active,
                    is_superuser=admin,
                )
            )
        db.commit()
        now = datetime.now(UTC).replace(microsecond=0)
        for user in db.query(User).all():
            db.add(
                AuthSession(
                    user_id=user.id,
                    created_at=now,
                    expires_at=now + timedelta(days=1),
                )
            )
        db.commit()
        yield db
    engine.dispose()


@pytest.fixture
def client(database: Session, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setattr(settings, "secret_key", token_urlsafe(48))
    app = create_app()

    async def get_test_session():
        # Adapt the synchronous in-memory session to the repository's async interface.
        with Session(database.get_bind(), expire_on_commit=False) as db:
            yield Mock(spec=AsyncSession, wraps=db)

    app.dependency_overrides[get_db_session] = get_test_session
    with TestClient(app) as test_client:
        yield test_client


def bearer(database: Session, user_id: int) -> dict[str, str]:
    user = database.get(User, user_id)
    auth_session = database.query(AuthSession).filter_by(user_id=user_id).one()
    issued_at = datetime.now(UTC).replace(microsecond=0)
    expires_at = auth_session.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    access, _ = create_login_tokens(
        user_id=user_id,
        session_id=auth_session.id,
        auth_version=user.auth_version,
        issued_at=issued_at,
        expires_at=expires_at,
        refresh_identifier=token_bytes(32),
    )
    return {"Authorization": f"Bearer {access}"}


def content_fields(path: str, label: str) -> dict:
    if path == "blogs":
        return {"title": label, "slug": label, "excerpt": label, "content": label}
    if path == "certificates":
        return {"title": label, "issuer": label, "issue_date": "2026"}
    if path == "testimonials":
        return {"name": label, "quote": label}
    return {"title": label, "slug": label, "summary": label}


@pytest.fixture(
    params=[
        content.Project,
        content.Blog,
        content.Certificate,
        content.Testimonial,
        content.Service,
    ],
    ids=lambda model: model.__tablename__,
)
def collection(request: pytest.FixtureRequest, database: Session) -> str:
    model = request.param
    path = model.__tablename__
    for key, label in enumerate(["first", "draft", "last"], start=1):
        fields = content_fields(path, label)
        if model is content.Blog:
            fields["created_at"] = datetime(2026, 1, key, tzinfo=UTC)
        else:
            fields["display_order"] = 4 - key
        database.add(model(id=key, is_published=label != "draft", **fields))
    database.commit()
    return f"/api/v1/{path}"


def test_public_list_only_includes_published_in_order(client: TestClient, collection: str) -> None:
    response = client.get(collection, params={"include_drafts": "true"})
    assert response.status_code == 200
    assert [item["id"] for item in response.json()] == [3, 1]
    assert response.headers["cache-control"] == "no-store"


def test_public_detail_hides_draft_like_missing_record(client: TestClient, collection: str) -> None:
    published = client.get(f"{collection}/1")
    assert published.status_code == 200
    assert published.json()["id"] == 1
    draft = client.get(f"{collection}/2")
    missing = client.get(f"{collection}/999")
    assert draft.status_code == missing.status_code == 404
    assert draft.json() == missing.json()


def test_admin_can_read_drafts(client: TestClient, collection: str, database: Session) -> None:
    headers = bearer(database, 1)
    listing = client.get(collection, headers=headers)
    assert listing.status_code == 200
    assert [record["id"] for record in listing.json()] == [3, 2, 1]
    draft = client.get(f"{collection}/2", headers=headers)
    assert draft.status_code == 200
    assert draft.json()["is_published"] is False
    for response in (listing, draft):
        assert response.headers["cache-control"] == "no-store"
        assert "Authorization" in response.headers["vary"]
    assert client.get(f"{collection}/999", headers=headers).status_code == 404


def test_admin_publication_lifecycle(
    client: TestClient, collection: str, database: Session
) -> None:
    headers = bearer(database, 1)
    payload = content_fields(collection.split("/")[-1], "new-item")
    created = client.post(collection, headers=headers, json={**payload, "is_published": False})
    assert created.status_code == 201
    key = created.json()["id"]
    detail = f"{collection}/{key}"
    assert client.get(detail).status_code == 404
    for published in (True, False):
        updated = client.put(detail, headers=headers, json={"is_published": published})
        assert updated.status_code == 200
        assert updated.json()["is_published"] is published
        assert client.get(detail).status_code == (200 if published else 404)
        public_ids = [item["id"] for item in client.get(collection).json()]
        assert (key in public_ids) is published
    assert client.delete(detail, headers=headers).status_code == 204
    assert client.get(detail, headers=headers).status_code == 404


@pytest.mark.parametrize(("user_id", "status"), [(None, 401), (2, 403)])
def test_content_writes_require_admin(
    client: TestClient, collection: str, database: Session, user_id: int | None, status: int
) -> None:
    headers = bearer(database, user_id) if user_id else {}
    payload = content_fields(collection.split("/")[-1], "blocked")
    detail = f"{collection}/2"
    assert client.post(collection, headers=headers, json=payload).status_code == status
    assert client.put(detail, headers=headers, json={"is_published": True}).status_code == status
    assert client.delete(detail, headers=headers).status_code == status


def test_draft_reads_require_active_admin_access_token(
    client: TestClient, collection: str, database: Session
) -> None:
    refresh = {"Authorization": f"Bearer {create_refresh_token('1')}"}
    for headers, status in [
        (bearer(database, 2), 403),
        (bearer(database, 3), 401),
        (refresh, 401),
    ]:
        assert client.get(collection, headers=headers).status_code == status
        assert client.get(f"{collection}/2", headers=headers).status_code == status


def test_public_content_reads_remain_anonymous_in_openapi() -> None:
    paths = create_app().openapi()["paths"]
    reads = {
        path: ops["get"]
        for path, ops in paths.items()
        if "get" in ops and "content" in ops["get"]["tags"]
    }
    assert len(reads) == 17
    for operation in reads.values():
        assert {} in operation.get("security", [{}])
