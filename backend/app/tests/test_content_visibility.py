from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from secrets import token_bytes, token_urlsafe
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api.v1.content import get_about_record
from app.core.config import settings
from app.core.security import create_login_tokens, create_refresh_token
from app.db.base import Base
from app.db.session import get_db_session
from app.main import create_app
from app.models import AuthSession, content
from app.models.message import Message
from app.models.user import User


@pytest.fixture
def database() -> Iterator[Session]:
    # Execute real SQL in isolation. Only this SQLite engine maps PostgreSQL JSONB to JSON.
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    compiler = engine.dialect.type_compiler_instance
    compiler.visit_JSONB = compiler.visit_JSON
    # Keep this SQLite route test limited to the tables it exercises. The rate-limit
    # bucket model has PostgreSQL-only interval constraints that this suite does not test.
    Base.metadata.create_all(
        engine,
        tables=[
            User.__table__,
            AuthSession.__table__,
            content.About.__table__,
            content.Skill.__table__,
            content.Project.__table__,
            content.Blog.__table__,
            content.Experience.__table__,
            content.Education.__table__,
            content.Certificate.__table__,
            content.Testimonial.__table__,
            content.Service.__table__,
            Message.__table__,
        ],
    )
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


@pytest.fixture(
    params=[content.About, content.Skill, content.Experience, content.Education],
    ids=lambda model: model.__tablename__,
)
def always_public_path(request: pytest.FixtureRequest, database: Session) -> tuple[str, str | None]:
    model = request.param
    if model is content.About:
        database.add(content.About(id=1, headline="Profile", summary="Public summary"))
        path = "/api/v1/about"
        detail = None
    elif model is content.Skill:
        database.add(content.Skill(id=1, name="Python", category="Backend"))
        path = "/api/v1/skills"
        detail = f"{path}/1"
    elif model is content.Experience:
        database.add(
            content.Experience(
                id=1,
                title="Developer",
                company="Example",
                start_date="2024",
            )
        )
        path = "/api/v1/experience"
        detail = f"{path}/1"
    else:
        database.add(
            content.Education(
                id=1,
                degree="MSc",
                institution="Example University",
                start_date="2020",
            )
        )
        path = "/api/v1/education"
        detail = f"{path}/1"
    database.commit()
    return path, detail


def test_about_skills_experience_education_are_public_for_anonymous_and_admin(
    client: TestClient,
    always_public_path: tuple[str, str | None],
    database: Session,
) -> None:
    path, detail = always_public_path
    headers = bearer(database, 1)
    anonymous = client.get(path)
    authenticated = client.get(path, headers=headers)
    assert anonymous.status_code == authenticated.status_code == 200
    assert anonymous.json() == authenticated.json()
    if path != "/api/v1/about":
        assert len(anonymous.json()["items"]) == 1
    if detail is not None:
        anonymous_detail = client.get(detail)
        authenticated_detail = client.get(detail, headers=headers)
        assert anonymous_detail.status_code == authenticated_detail.status_code == 200
        assert anonymous_detail.json() == authenticated_detail.json()


def test_about_singleton_create_update_and_authorization(
    client: TestClient, database: Session
) -> None:
    assert client.get("/api/v1/about").json() is None
    payload = {"headline": "First", "summary": "Initial profile."}
    assert client.put("/api/v1/about", json=payload).status_code == 401
    assert (
        client.put("/api/v1/about", headers=bearer(database, 2), json=payload).status_code
        == 403
    )

    headers = bearer(database, 1)
    created = client.put("/api/v1/about", headers=headers, json=payload)
    assert created.status_code == 200
    assert created.json()["headline"] == "First"
    assert "singleton_key" not in created.json()

    updated = client.put(
        "/api/v1/about",
        headers=headers,
        json={"headline": "Updated", "summary": "Updated profile."},
    )
    assert updated.status_code == 200
    public = client.get("/api/v1/about")
    assert public.status_code == 200
    assert public.json()["headline"] == "Updated"
    assert public.json()["summary"] == "Updated profile."
    assert database.query(content.About).count() == 1


def test_about_database_constraint_rejects_second_record(
    client: TestClient, database: Session
) -> None:
    database.add(content.About(headline="First", summary="Kept."))
    database.commit()
    database.add(content.About(headline="Second", summary="Rejected."))
    with pytest.raises(IntegrityError):
        database.commit()
    database.rollback()
    rows = database.query(content.About).all()
    assert len(rows) == 1
    assert rows[0].headline == "First"
    public = client.get("/api/v1/about")
    assert public.status_code == 200
    assert public.json()["headline"] == "First"


@pytest.mark.anyio
async def test_about_endpoint_fails_safely_if_legacy_duplicates_are_found() -> None:
    first = content.About(id=1, headline="First", summary="One.")
    second = content.About(id=2, headline="Second", summary="Two.")
    result = SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [first, second]))
    session = SimpleNamespace(execute=AsyncMock(return_value=result))

    with pytest.raises(HTTPException) as exc_info:
        await get_about_record(session)

    assert exc_info.value.status_code == 500
    assert exc_info.value.detail == "About content is unavailable because of a data-integrity issue."


def test_public_list_only_includes_published_in_order(client: TestClient, collection: str) -> None:
    first = client.get(collection, params={"include_drafts": "true", "page_size": 1})
    second = client.get(collection, params={"page": 2, "page_size": 1})
    assert first.status_code == second.status_code == 200
    assert [item["id"] for item in first.json()["items"]] == [3]
    assert [item["id"] for item in second.json()["items"]] == [1]
    body = first.json()
    assert body == {
        "items": body["items"],
        "page": 1,
        "page_size": 1,
        "total": 2,
        "total_pages": 2,
        "has_next": True,
        "has_previous": False,
    }
    assert second.json()["has_next"] is False
    assert second.json()["has_previous"] is True
    assert first.headers["cache-control"] == second.headers["cache-control"] == "no-store"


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
    listing = client.get(collection, headers=headers, params={"page": 2, "page_size": 1})
    assert listing.status_code == 200
    assert [record["id"] for record in listing.json()["items"]] == [2]
    assert listing.json()["total"] == 3
    assert listing.json()["total_pages"] == 3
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
        public_ids = [
            item["id"] for item in client.get(collection).json()["items"]
        ]
        assert (key in public_ids) is published
    assert client.delete(detail, headers=headers).status_code == 204
    assert client.get(detail, headers=headers).status_code == 404


def test_pagination_pages_totals_and_empty_results(
    client: TestClient, database: Session
) -> None:
    database.add_all(
        [
            content.Skill(id=item_id, name=f"Skill {item_id}", category="Tools", display_order=item_id)
            for item_id in range(1, 6)
        ]
    )
    database.commit()
    pages = [
        client.get("/api/v1/skills", params={"page": page, "page_size": 2})
        for page in (1, 2, 3, 4)
    ]
    assert all(response.status_code == 200 for response in pages)
    assert [[item["id"] for item in response.json()["items"]] for response in pages] == [
        [1, 2],
        [3, 4],
        [5],
        [],
    ]
    for response in pages:
        assert response.json()["total"] == 5
        assert response.json()["total_pages"] == 3
    assert pages[0].json()["has_previous"] is False
    assert pages[1].json()["has_previous"] is True
    assert pages[1].json()["has_next"] is True
    assert pages[2].json()["has_next"] is False
    assert pages[3].json()["has_next"] is False

    empty = client.get("/api/v1/experience", params={"page": 1})
    assert empty.status_code == 200
    assert empty.json() == {
        "items": [],
        "page": 1,
        "page_size": 25,
        "total": 0,
        "total_pages": 0,
        "has_next": False,
        "has_previous": False,
    }


@pytest.mark.parametrize(
    ("params", "status_code"),
    [
        ({"page": 0}, 422),
        ({"page": -1}, 422),
        ({"page": "invalid"}, 422),
        ({"page_size": 0}, 422),
        ({"page_size": -1}, 422),
        ({"page_size": 101}, 422),
        ({"page_size": "invalid"}, 422),
    ],
)
def test_invalid_pagination_is_rejected(
    client: TestClient, params: dict[str, object], status_code: int
) -> None:
    response = client.get("/api/v1/skills", params=params)
    assert response.status_code == status_code


def test_maximum_page_size_is_accepted(client: TestClient) -> None:
    response = client.get("/api/v1/skills", params={"page_size": 100})
    assert response.status_code == 200
    assert response.json()["page_size"] == 100


def test_every_collection_list_uses_the_page_response_shape(client: TestClient) -> None:
    expected_keys = {
        "items",
        "page",
        "page_size",
        "total",
        "total_pages",
        "has_next",
        "has_previous",
    }
    for endpoint in (
        "skills",
        "projects",
        "blogs",
        "experience",
        "education",
        "certificates",
        "testimonials",
        "services",
    ):
        response = client.get(f"/api/v1/{endpoint}")
        assert response.status_code == 200
        assert set(response.json()) == expected_keys


def test_stable_tie_breaker_and_database_query_limit(
    client: TestClient, database: Session
) -> None:
    database.add_all(
        [
            content.Skill(id=3, name="Three", category="Tools", display_order=5),
            content.Skill(id=1, name="One", category="Tools", display_order=5),
            content.Skill(id=2, name="Two", category="Tools", display_order=5),
        ]
    )
    database.commit()
    statements: list[str] = []
    engine = database.get_bind()

    def capture(_connection, _cursor, statement, _parameters, _context, _many) -> None:
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", capture)
    try:
        first = client.get("/api/v1/skills", params={"page": 1, "page_size": 2})
        second = client.get("/api/v1/skills", params={"page": 2, "page_size": 2})
    finally:
        event.remove(engine, "before_cursor_execute", capture)

    assert first.status_code == second.status_code == 200
    assert [item["id"] for item in first.json()["items"]] == [1, 2]
    assert [item["id"] for item in second.json()["items"]] == [3]
    assert first.json()["total"] == 3
    assert first.json()["total_pages"] == 2
    assert first.json()["has_next"] is True
    assert first.json()["has_previous"] is False
    assert second.json()["has_next"] is False
    assert second.json()["has_previous"] is True
    page_queries = [sql.lower() for sql in statements if "select skills." in sql.lower()]
    assert len(page_queries) == 2
    assert all("limit" in sql and "offset" in sql for sql in page_queries)


def test_contact_messages_are_admin_only_and_paginated(
    client: TestClient, database: Session
) -> None:
    created_at = datetime(2026, 1, 1, tzinfo=UTC)
    database.add_all(
        [
            Message(
                id=item_id,
                name=f"Contact {item_id}",
                email=f"contact{item_id}@example.com",
                subject="Hello",
                message="A contact message body.",
                created_at=created_at,
            )
            for item_id in (3, 1, 2)
        ]
    )
    database.commit()

    assert client.get("/api/v1/contact").status_code == 401
    response = client.get(
        "/api/v1/contact",
        headers=bearer(database, 1),
        params={"page": 2, "page_size": 2},
    )
    assert response.status_code == 200
    assert [item["id"] for item in response.json()["items"]] == [3]
    assert response.json()["total"] == 3
    assert response.json()["page"] == 2


@pytest.mark.parametrize(
    ("query", "expected_id"),
    [
        ("Ada", 11),
        ("ada@example.com", 11),
        ("Invoice", 11),
        ("renewal details", 12),
    ],
)
def test_contact_search_matches_sender_email_subject_and_body(
    client: TestClient, database: Session, query: str, expected_id: int
) -> None:
    database.add_all(
        [
            Message(id=11, name="Ada Lovelace", email="ada@example.com", subject="Invoice question", message="Please clarify billing.", is_read=False),
            Message(id=12, name="Grace Hopper", email="grace@example.com", subject="Contract", message="Need renewal details soon.", is_read=True),
        ]
    )
    database.commit()

    response = client.get(
        "/api/v1/contact", headers=bearer(database, 1), params={"q": query}
    )

    assert response.status_code == 200
    assert [item["id"] for item in response.json()["items"]] == [expected_id]
    assert response.json()["total"] == 1


def test_contact_unread_and_search_filters_apply_before_count_and_pagination(
    client: TestClient, database: Session
) -> None:
    database.add_all(
        [
            Message(id=21, name="Ada", email="ada@example.com", subject="Portfolio", message="Hello unread", is_read=False),
            Message(id=22, name="Ada", email="ada@example.com", subject="Portfolio follow up", message="Hello read", is_read=True),
            Message(id=23, name="Ada", email="ada@example.com", subject="Portfolio update", message="Another unread", is_read=False),
        ]
    )
    database.commit()

    response = client.get(
        "/api/v1/contact",
        headers=bearer(database, 1),
        params={"q": "Ada", "unread_only": "true", "page": 2, "page_size": 1},
    )

    assert response.status_code == 200
    assert [item["id"] for item in response.json()["items"]] == [23]
    assert response.json()["total"] == 2
    assert response.json()["total_pages"] == 2


def test_contact_blank_search_is_ignored_and_unread_filter_remains_admin_only(
    client: TestClient, database: Session
) -> None:
    database.add(Message(id=31, name="Unread", email="unread@example.com", subject="Hi", message="Body", is_read=False))
    database.add(Message(id=32, name="Read", email="read@example.com", subject="Hi", message="Body", is_read=True))
    database.commit()

    response = client.get(
        "/api/v1/contact", headers=bearer(database, 1), params={"q": "   "}
    )
    assert response.status_code == 200
    assert response.json()["total"] == 2

    unread = client.get(
        "/api/v1/contact", headers=bearer(database, 1), params={"unread_only": "true"}
    )
    assert unread.status_code == 200
    assert unread.json()["total"] == 1
    assert all(not item["is_read"] for item in unread.json()["items"])


def test_contact_create_commits_and_preserves_created_response(
    client: TestClient, database: Session
) -> None:
    response = client.post(
        "/api/v1/contact",
        json={
            "name": "Visitor",
            "email": "visitor@example.com",
            "subject": "Question",
            "message": "I would like to know more.",
        },
    )

    assert response.status_code == 201
    assert response.json() == {"detail": "Your message has been received. Thank you."}
    assert database.query(Message).filter_by(email="visitor@example.com").count() == 1


def test_successful_public_contact_submission_appears_in_admin_inbox(
    client: TestClient, database: Session
) -> None:
    submission = {
        "name": "Isolated Inbox Visitor",
        "email": "inbox-visitor@example.com",
        "subject": "Portfolio question",
        "message": "This isolated test submission should appear in the inbox.",
    }
    created = client.post("/api/v1/contact", json=submission)
    assert created.status_code == 201
    assert created.json() == {"detail": "Your message has been received. Thank you."}

    inbox = client.get(
        "/api/v1/contact",
        headers=bearer(database, 1),
        params={"q": "inbox-visitor@example.com", "unread_only": "true"},
    )
    assert inbox.status_code == 200
    assert inbox.json()["total"] == 1
    assert len(inbox.json()["items"]) == 1
    item = inbox.json()["items"][0]
    assert item["name"] == submission["name"]
    assert item["email"] == submission["email"]
    assert item["subject"] == submission["subject"]
    assert item["message"] == submission["message"]
    assert item["is_read"] is False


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
    assert len(reads) == 18
    assert "/api/v1/about/resume.pdf" in reads
    for operation in reads.values():
        assert {} in operation.get("security", [{}])
