import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from secrets import token_urlsafe
from time import time
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import jwt
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import security
from app.core.config import Settings
from app.db.session import get_db_session
from app.main import create_app

AUTH = "/api/v1/auth"


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    for name in (
        "APP_ENV",
        "DEBUG",
        "SECRET_KEY",
        "JWT_ALGORITHM",
        "ACCESS_TOKEN_EXPIRE_MINUTES",
        "REFRESH_TOKEN_EXPIRE_DAYS",
        "AUTH_RATE_LIMIT_MAX_ACTIVE_BUCKETS",
        "AUTH_RATE_LIMIT_CLEANUP_BATCH_SIZE",
        "AUTH_LOGIN_IDENTIFIER_LIMIT",
        "AUTH_LOGIN_IDENTIFIER_WINDOW_SECONDS",
        "AUTH_LOGIN_CLIENT_LIMIT",
        "AUTH_LOGIN_CLIENT_WINDOW_SECONDS",
        "AUTH_REFRESH_SESSION_LIMIT",
        "AUTH_REFRESH_SESSION_WINDOW_SECONDS",
        "AUTH_REFRESH_CLIENT_LIMIT",
        "AUTH_REFRESH_CLIENT_WINDOW_SECONDS",
        "AUTH_LOGOUT_SESSION_LIMIT",
        "AUTH_LOGOUT_SESSION_WINDOW_SECONDS",
        "AUTH_LOGOUT_CLIENT_LIMIT",
        "AUTH_LOGOUT_CLIENT_WINDOW_SECONDS",
    ):
        monkeypatch.delenv(name, raising=False)
    config = Settings(_env_file=None, app_env="test", secret_key=token_urlsafe(48))
    monkeypatch.setattr(security, "settings", config)
    return config


@pytest.mark.parametrize(
    "kind", ["missing", "empty", "placeholder", "template", "short", "repeated"]
)
def test_production_rejects_unsafe_key(kind: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", " Production ")
    monkeypatch.setenv("DEBUG", "false")
    monkeypatch.setenv("AUTH_RATE_LIMIT_MAX_ACTIVE_BUCKETS", "10000")
    key = {
        "missing": None,
        "empty": "",
        "placeholder": "change-this-before-production",
        "template": "replace-with-a-random-key-before-starting",
        "short": token_urlsafe(32)[:31],
        "repeated": "a" * 40,
    }[kind]
    if key is not None:
        monkeypatch.setenv("SECRET_KEY", key)
    with pytest.raises(ValidationError, match="SECRET_KEY") as error:
        Settings(_env_file=None)
    if key:
        exc = error.value
        assert_redacted(key, str(exc), repr(exc), exc.json(), str(exc.errors()))


def test_production_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    key = token_urlsafe(32)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("SECRET_KEY", key)
    monkeypatch.setenv("DEBUG", "false")
    monkeypatch.setenv("AUTH_RATE_LIMIT_MAX_ACTIVE_BUCKETS", "10000")
    monkeypatch.setenv(
        "DATABASE_URL", "postgresql+asyncpg://arsira_test:random-test-value@db.example.test/arsira"
    )
    monkeypatch.setenv("CORS_ORIGINS", "https://cms.example.test,https://site.example.test")
    config = Settings(_env_file=None)
    if config.secret_key != key:
        pytest.fail("Configured signing key was replaced", pytrace=False)
    assert_redacted(key, repr(config))
    assert "secret_key" not in config.model_dump()
    assert config.jwt_algorithm == "HS256"
    assert config.access_token_expire_minutes == 30
    assert config.refresh_token_expire_days == 7
    assert config.auth_rate_limit_max_active_buckets == 10_000
    assert config.auth_rate_limit_cleanup_batch_size == 500
    assert config.auth_login_identifier_limit == 5
    assert config.auth_login_identifier_window_seconds == 900
    assert config.auth_refresh_session_limit == 30
    assert config.auth_logout_client_limit == 120
    monkeypatch.setenv("DEBUG", "true")
    with pytest.raises(ValidationError, match="DEBUG") as error:
        Settings(_env_file=None)
    assert_redacted(key, str(error.value))


def test_production_requires_rate_limit_capacity(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AUTH_RATE_LIMIT_MAX_ACTIVE_BUCKETS", raising=False)
    with pytest.raises(ValidationError, match="AUTH_RATE_LIMIT_MAX_ACTIVE_BUCKETS"):
        Settings(
            _env_file=None,
            app_env="production",
            debug=False,
            secret_key=token_urlsafe(48),
            database_url="postgresql+asyncpg://arsira_test:random-test-value@db.example.test/arsira",
            cors_origins=["https://cms.example.test"],
        )


@pytest.mark.parametrize(
    "database_url",
    [
        "postgresql+asyncpg://postgres:postgres@db.example.test/portfolio_cms",
        "postgresql+asyncpg://arsira:replace-with-a-strong-password@db.example.test/arsira",
        "postgresql+asyncpg://arsira:random-test-value@localhost/arsira",
        "postgresql+asyncpg://arsira:random-test-value@db/arsira",
        "sqlite:///./portfolio.db",
    ],
)
def test_production_rejects_unsafe_database_urls(database_url: str) -> None:
    with pytest.raises(ValidationError, match="DATABASE_URL"):
        Settings(
            _env_file=None,
            app_env="production",
            debug=False,
            secret_key=token_urlsafe(48),
            database_url=database_url,
            cors_origins=["https://cms.example.test"],
            auth_rate_limit_max_active_buckets=10_000,
        )


def test_production_requires_explicit_database_url() -> None:
    with pytest.raises(ValidationError, match="DATABASE_URL"):
        Settings(
            _env_file=None,
            app_env="production",
            debug=False,
            secret_key=token_urlsafe(48),
            cors_origins=["https://cms.example.test"],
            auth_rate_limit_max_active_buckets=10_000,
        )


def test_production_rejects_default_local_cors_origins() -> None:
    with pytest.raises(ValidationError, match="CORS_ORIGINS"):
        Settings(
            _env_file=None,
            app_env="production",
            debug=False,
            secret_key=token_urlsafe(48),
            database_url="postgresql+asyncpg://arsira_test:random-test-value@db.example.test/arsira",
            auth_rate_limit_max_active_buckets=10_000,
        )


@pytest.mark.parametrize(
    "cors_origins",
    [
        ["http://localhost:8080"],
        ["https://*.example.test"],
        ["https://cms.example.test/path"],
        ["*"],
    ],
)
def test_production_rejects_unsafe_cors_origins(cors_origins: list[str]) -> None:
    with pytest.raises(ValidationError, match="CORS_ORIGINS"):
        Settings(
            _env_file=None,
            app_env="production",
            debug=False,
            secret_key=token_urlsafe(48),
            database_url="postgresql+asyncpg://arsira_test:random-test-value@db.example.test/arsira",
            cors_origins=cors_origins,
            auth_rate_limit_max_active_buckets=10_000,
        )


def test_production_minimum_key_and_maximum_lifetimes() -> None:
    config = Settings(
        _env_file=None,
        app_env="production",
        debug=False,
        secret_key=token_urlsafe(32)[:32],
        access_token_expire_minutes=60,
        refresh_token_expire_days=30,
        auth_rate_limit_max_active_buckets=10_000,
        database_url="postgresql+asyncpg://arsira_test:random-test-value@db.example.test/arsira",
        cors_origins=["https://cms.example.test"],
    )
    assert config.access_token_expire_minutes == 60
    assert config.refresh_token_expire_days == 30


@pytest.mark.parametrize("env", ["local", "dev", "development", "test"])
def test_local_key_is_ephemeral_without_configured_secret(env: str) -> None:
    first = Settings(_env_file=None, app_env=env)
    second = Settings(
        _env_file=None, app_env=env, debug=True, secret_key="change-this-before-production"
    )
    assert first.debug is False
    assert second.debug is True
    if any(len(config.secret_key.encode()) < 32 for config in (first, second)):
        pytest.fail("Development key too short", pytrace=False)
    if first.secret_key == second.secret_key:
        pytest.fail("Development key was reused", pytrace=False)
    assert first.auth_rate_limit_max_active_buckets == 10_000


def test_production_overrides_local_dotenv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dotenv = tmp_path / ".env"
    dotenv.write_text("APP_ENV=local\nDEBUG=true\n", encoding="utf-8")
    monkeypatch.setenv("APP_ENV", "production")
    with pytest.raises(ValidationError, match="DEBUG"):
        Settings(_env_file=dotenv)
    monkeypatch.setenv("DEBUG", "false")
    with pytest.raises(ValidationError, match="SECRET_KEY"):
        Settings(_env_file=dotenv)
    monkeypatch.setenv("SECRET_KEY", token_urlsafe(48))
    monkeypatch.setenv("AUTH_RATE_LIMIT_MAX_ACTIVE_BUCKETS", "10000")
    monkeypatch.setenv(
        "DATABASE_URL", "postgresql+asyncpg://arsira_test:random-test-value@db.example.test/arsira"
    )
    monkeypatch.setenv("CORS_ORIGINS", "https://cms.example.test")
    config = Settings(_env_file=dotenv)
    assert config.app_env == "production"
    assert config.debug is False


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("JWT_ALGORITHM", "none"),
        ("JWT_ALGORITHM", "HS512"),
        ("ACCESS_TOKEN_EXPIRE_MINUTES", "0"),
        ("ACCESS_TOKEN_EXPIRE_MINUTES", "-1"),
        ("ACCESS_TOKEN_EXPIRE_MINUTES", "61"),
        ("REFRESH_TOKEN_EXPIRE_DAYS", "0"),
        ("REFRESH_TOKEN_EXPIRE_DAYS", "-1"),
        ("REFRESH_TOKEN_EXPIRE_DAYS", "31"),
        ("AUTH_RATE_LIMIT_MAX_ACTIVE_BUCKETS", "0"),
        ("AUTH_RATE_LIMIT_MAX_ACTIVE_BUCKETS", "10000001"),
        ("AUTH_RATE_LIMIT_CLEANUP_BATCH_SIZE", "0"),
        ("AUTH_RATE_LIMIT_CLEANUP_BATCH_SIZE", "10001"),
    ],
)
def test_invalid_configuration(monkeypatch: pytest.MonkeyPatch, name: str, value: str) -> None:
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def assert_redacted(key: str, *outputs: str) -> None:
    if key and any(key in output for output in outputs):
        pytest.fail("Signing key leaked in settings output", pytrace=False)


@pytest.mark.parametrize("env", [None, "", "  ", "prodution", "preview"])
@pytest.mark.parametrize("debug", [False, True])
def test_missing_or_unknown_environment(
    monkeypatch: pytest.MonkeyPatch, env: str | None, debug: bool
) -> None:
    if env is not None:
        monkeypatch.setenv("APP_ENV", env)
    key = token_urlsafe(48)
    with pytest.raises(ValidationError, match="APP_ENV") as error:
        Settings(_env_file=None, secret_key=key, debug=debug)
    exc = error.value
    assert_redacted(key, str(exc), repr(exc), exc.json(), str(exc.errors()))


@pytest.mark.parametrize("env", ["production", "prod", " STAGING "])
def test_deployed_environments_fail_closed(env: str, monkeypatch: pytest.MonkeyPatch) -> None:
    def no_fallback(size: int) -> str:
        pytest.fail("Generated a development key for a deployed environment")

    monkeypatch.setattr("app.core.config.token_urlsafe", no_fallback)
    with pytest.raises(ValidationError, match="SECRET_KEY"):
        Settings(_env_file=None, app_env=env, debug=False)

    key = token_urlsafe(48)
    with pytest.raises(ValidationError, match="DEBUG") as error:
        Settings(_env_file=None, app_env=env, debug=True, secret_key=key)
    exc = error.value
    assert_redacted(key, str(exc), repr(exc), exc.json(), str(exc.errors()))

    config = Settings(
        _env_file=None,
        app_env=env,
        secret_key=key,
        auth_rate_limit_max_active_buckets=10_000,
        database_url="postgresql+asyncpg://arsira_test:random-test-value@db.example.test/arsira",
        cors_origins=["https://cms.example.test"],
    )
    assert config.app_env == env.strip().lower()
    assert config.debug is False
    assert_redacted(key, repr(config), str(config), config.model_dump_json())


@pytest.mark.parametrize(
    ("env", "debug", "with_key", "expected_error"),
    [
        (None, "false", True, "APP_ENV"),
        ("unexpected", "true", True, "APP_ENV"),
        ("staging", "true", True, "DEBUG"),
        ("production", "true", True, "DEBUG"),
        ("production", "false", False, "SECRET_KEY"),
        ("production", "false", True, None),
        ("local", "true", False, None),
    ],
)
def test_application_startup(
    tmp_path: Path, env: str | None, debug: str, with_key: bool, expected_error: str | None
) -> None:
    # Import the ASGI entry point in a fresh process, isolated from .env and cached settings.
    environment = {
        "PYTHONPATH": str(Path(__file__).resolve().parents[2]),
        "DEBUG": debug,
        "DATABASE_URL": "postgresql+asyncpg://127.0.0.1:1/isolated",
        "UPLOAD_DIR": str(tmp_path / "uploads"),
    }
    if env is not None:
        environment["APP_ENV"] = env
    if with_key:
        environment["SECRET_KEY"] = token_urlsafe(48)
        if env in {"production", "prod", "staging"}:
            environment["AUTH_RATE_LIMIT_MAX_ACTIVE_BUCKETS"] = "10000"
            environment["DATABASE_URL"] = (
                "postgresql+asyncpg://arsira_test:random-test-value@db.example.test/arsira"
            )
            environment["CORS_ORIGINS"] = "https://cms.example.test"
    result = subprocess.run(
        [sys.executable, "-B", "-c", "from app.main import app"],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert_redacted(environment.get("SECRET_KEY", ""), result.stdout, result.stderr)
    if expected_error is None:
        assert result.returncode == 0
    else:
        assert result.returncode != 0
        assert "ValidationError" in result.stderr
        assert expected_error in result.stderr
        assert not (tmp_path / "uploads").exists()


@pytest.fixture
def session() -> Mock:
    return Mock(spec=AsyncSession)


@pytest.fixture
def client(session: Mock, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    async def allow_rate_limit(*_args, **_kwargs):
        return None

    monkeypatch.setattr("app.api.v1.auth.enforce_auth_rate_limit", allow_rate_limit)
    app = create_app()
    app.dependency_overrides[get_db_session] = lambda: session
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(params=["access", "refresh"])
def claims(request: pytest.FixtureRequest) -> dict:
    now = int(time())
    payload = {"sub": "1", "type": request.param, "iat": now, "exp": now + 120}
    if request.param == "access":
        payload.update(sid=str(uuid4()), ver=0)
    return payload


def assert_invalid(client: TestClient, session: Mock, purpose: str, token: str) -> None:
    if purpose == "access":
        response = client.get(f"{AUTH}/me", headers={"Authorization": f"Bearer {token}"})
    else:
        response = client.post(f"{AUTH}/refresh", json={"refresh_token": token})
    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid or expired token."}
    session.get.assert_not_awaited()


def signed(claims: dict) -> str:
    return jwt.encode(claims, security.settings.secret_key, algorithm="HS256")


@pytest.mark.parametrize("field", ["sub", "type", "iat", "exp"])
def test_missing_claim(client: TestClient, session: Mock, claims: dict, field: str) -> None:
    purpose = claims["type"]
    del claims[field]
    assert_invalid(client, session, purpose, signed(claims))


@pytest.mark.parametrize(
    "subject",
    [
        None,
        False,
        1,
        1.0,
        [],
        {},
        "",
        "0",
        "-1",
        "+1",
        "01",
        " 1",
        "1 ",
        "1.0",
        "1_0",
        "١",
        "abc",
        "2147483648",
        "9" * 100,
    ],
)
def test_invalid_subject(client: TestClient, session: Mock, claims: dict, subject: object) -> None:
    claims["sub"] = subject
    assert_invalid(client, session, claims["type"], signed(claims))


@pytest.mark.parametrize("subject", ["1", "2147483647"])
def test_canonical_subject_and_clock_skew(claims: dict, subject: str) -> None:
    claims.update(sub=subject, iat=int(time()) + 30)
    assert security.token_user_id(signed(claims), claims["type"]) == int(subject)


@pytest.mark.parametrize("field", ["iat", "exp"])
@pytest.mark.parametrize("value", [None, True, [], {}, "invalid", "numeric-string", "fractional"])
def test_invalid_timestamps(
    client: TestClient, session: Mock, claims: dict, field: str, value: object
) -> None:
    if value == "numeric-string":
        value = str(claims[field])
    elif value == "fractional":
        value = claims[field] + 0.5
    claims[field] = value
    assert_invalid(client, session, claims["type"], signed(claims))


@pytest.mark.parametrize(
    ("issued", "expires"),
    [
        (-10, -1),
        (5, 5),
        (10, 5),
        (60, 120),
    ],
)
def test_invalid_time_window(
    client: TestClient, session: Mock, claims: dict, issued: int, expires: int
) -> None:
    now = int(time())
    claims.update(iat=now + issued, exp=now + expires)
    assert_invalid(client, session, claims["type"], signed(claims))


def test_configured_lifetime(
    client: TestClient, session: Mock, claims: dict, isolated_settings: Settings
) -> None:
    isolated_settings.access_token_expire_minutes = 1
    isolated_settings.refresh_token_expire_days = 1
    purpose = claims["type"]
    claims["exp"] = claims["iat"] + (60 if purpose == "access" else 86400)
    assert security.token_user_id(signed(claims), purpose) == 1
    claims["exp"] += 1
    assert_invalid(client, session, purpose, signed(claims))


def test_wrong_signature_and_purpose(client: TestClient, session: Mock, claims: dict) -> None:
    purpose = claims["type"]
    wrong_key = jwt.encode(claims, token_urlsafe(48), algorithm="HS256")
    assert_invalid(client, session, purpose, wrong_key)
    wrong_algorithm = jwt.encode(claims, security.settings.secret_key, algorithm="HS512")
    assert_invalid(client, session, purpose, wrong_algorithm)
    opposite = "refresh" if purpose == "access" else "access"
    assert_invalid(client, session, opposite, signed(claims))


def test_access_session_lookup_failure_fails_closed(
    client: TestClient, session: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    marker = token_urlsafe(32)
    session.get.return_value = SimpleNamespace(
        id=1, is_active=True, is_superuser=True, auth_version=0
    )
    session.scalar.side_effect = RuntimeError(marker)
    now = int(time())
    token = signed(
        {
            "sub": "1",
            "type": "access",
            "sid": str(uuid4()),
            "ver": 0,
            "iat": now,
            "exp": now + 120,
        }
    )

    response = client.get(f"{AUTH}/me", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 503
    assert response.json() == {"detail": "Authentication service temporarily unavailable."}
    assert marker not in response.text
    session.scalar.assert_awaited_once()


@pytest.mark.parametrize("path", ["login", "refresh"])
def test_auth_validation_does_not_echo_input(client: TestClient, path: str) -> None:
    marker = token_urlsafe(32)
    body = (
        {"password": marker, "username": marker[:2]}
        if path == "login"
        else {"refresh_token": [marker]}
    )
    for payload in (body, {"other": marker}, [marker]):
        response = client.post(f"{AUTH}/{path}", json=payload)
        assert response.status_code == 422
        assert marker not in response.text
        assert response.json()["detail"] == [
            {"type": "value_error", "loc": ["body"], "msg": "Invalid authentication request."}
        ]


def test_invalid_password_is_redacted(client: TestClient) -> None:
    marker = token_urlsafe(64)
    response = client.post(f"{AUTH}/login", json={"username": "test-user", "password": marker})
    assert response.status_code == 422
    assert marker not in response.text


def test_unrelated_validation_is_unchanged(client: TestClient) -> None:
    response = client.get("/api/v1/skills/invalid")
    assert response.status_code == 422
    error = response.json()["detail"][0]
    assert error["loc"] == ["path", "skill_id"]
    assert error["type"] == "int_parsing"
