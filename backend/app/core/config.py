from functools import lru_cache
from secrets import token_urlsafe
from typing import Annotated, Any, Literal, Self

from pydantic import (
    Field,
    ModelWrapValidatorHandler,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

Environment = Literal["local", "dev", "development", "test", "staging", "prod", "production"]
LOCAL_ENVIRONMENTS = frozenset({"local", "dev", "development", "test"})


class Settings(BaseSettings):
    app_name: str = "Portfolio CMS API"
    app_env: Environment = Field(validation_alias="APP_ENV")
    debug: bool = False
    api_v1_prefix: str = "/api/v1"
    database_url: str = Field(
        default="postgresql+asyncpg://postgres:postgres@localhost:5432/portfolio_cms",
        validation_alias="DATABASE_URL",
    )
    cors_origins: Annotated[list[str], NoDecode] = [
        "http://localhost:5173",
        "http://localhost:5174",
        "http://localhost:5175",
        "http://localhost:3000",
        "http://127.0.0.1:5173",
        "http://127.0.0.1:5174",
        "http://127.0.0.1:5175",
        "http://127.0.0.1:3000",
    ]
    secret_key: str = Field(
        default="",
        repr=False,
        exclude=True,
        validation_alias="SECRET_KEY",
    )
    jwt_algorithm: Literal["HS256"] = "HS256"
    access_token_expire_minutes: int = Field(
        default=30,
        ge=1,
        le=60,
        validation_alias="ACCESS_TOKEN_EXPIRE_MINUTES",
    )
    refresh_token_expire_days: int = Field(
        default=7,
        ge=1,
        le=30,
        validation_alias="REFRESH_TOKEN_EXPIRE_DAYS",
    )
    # Production stays unset until database storage headroom has been measured.
    auth_rate_limit_max_active_buckets: int | None = Field(
        default=None,
        ge=1,
        le=10_000_000,
        validation_alias="AUTH_RATE_LIMIT_MAX_ACTIVE_BUCKETS",
    )
    auth_rate_limit_cleanup_batch_size: int = Field(
        default=500,
        ge=1,
        le=10_000,
        validation_alias="AUTH_RATE_LIMIT_CLEANUP_BATCH_SIZE",
    )
    upload_dir: str = Field(default="uploads", validation_alias="UPLOAD_DIR")
    upload_mount_path: str = Field(default="/uploads", validation_alias="UPLOAD_MOUNT_PATH")
    public_upload_base_url: str = Field(
        default="/uploads",
        validation_alias="PUBLIC_UPLOAD_BASE_URL",
    )
    bootstrap_admin_email: str | None = Field(
        default=None,
        validation_alias="BOOTSTRAP_ADMIN_EMAIL",
    )
    bootstrap_admin_username: str | None = Field(
        default=None,
        validation_alias="BOOTSTRAP_ADMIN_USERNAME",
    )
    bootstrap_admin_password: str | None = Field(
        default=None,
        validation_alias="BOOTSTRAP_ADMIN_PASSWORD",
    )

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
        populate_by_name=True,
    )

    @field_validator("app_env", mode="before")
    @classmethod
    def normalize_environment(cls, value: Any) -> Any:
        return value.strip().lower() if isinstance(value, str) else value

    @model_validator(mode="after")
    def check_environment_policy(self) -> Self:
        key = self.secret_key.strip()
        normalized = key.lower()
        if self.app_env in LOCAL_ENVIRONMENTS:
            if normalized in {"", "change-this-before-production"}:
                self.secret_key = token_urlsafe(32)
            if self.auth_rate_limit_max_active_buckets is None:
                self.auth_rate_limit_max_active_buckets = 10_000
            return self

        if self.debug:
            raise ValueError("Set DEBUG=false outside local development and tests.")
        if (
            len(key.encode("utf-8")) < 32
            or len(set(key)) == 1
            or normalized.startswith(
                ("change-this", "change-me", "changeme", "replace", "your-secret")
            )
        ):
            raise ValueError(
                "SECRET_KEY must be a non-placeholder random key of at least 32 bytes."
            )
        return self

    @model_validator(mode="wrap")
    @classmethod
    def redact_settings_errors(cls, data: Any, handler: ModelWrapValidatorHandler[Self]) -> Self:
        # Missing fields and model-level errors can include the entire settings input.
        # hide_input_in_errors alone only protects the formatted exception.
        try:
            return handler(data)
        except ValidationError as exc:
            raise ValidationError.from_exception_data(
                cls.__name__, exc.errors(include_input=False, include_url=False), hide_input=True
            ) from None

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: str | list[str]) -> list[str]:
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @field_validator("database_url", mode="before")
    @classmethod
    def use_asyncpg_driver(cls, value: str) -> str:
        """Use the async PostgreSQL driver for local and Render URLs."""
        for prefix in (
            "postgres://",
            "postgresql://",
            "postgresql+psycopg://",
            "postgresql+psycopg2://",
        ):
            if value.startswith(prefix):
                return "postgresql+asyncpg://" + value[len(prefix) :]
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
