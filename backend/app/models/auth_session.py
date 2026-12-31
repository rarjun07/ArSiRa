"""Persistence for authentication sessions and their refresh-token history."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.user import User


class AuthSession(Base):
    __tablename__ = "auth_sessions"
    __table_args__ = (
        # The composite target prevents a token from claiming another session's family.
        UniqueConstraint("id", "family_id", name="uq_auth_sessions_id_family"),
        CheckConstraint("expires_at > created_at", name="ck_auth_sessions_expiry"),
        CheckConstraint("revoked_at >= created_at", name="ck_auth_sessions_revoked"),
        CheckConstraint(
            "revocation_reason IS NULL OR revoked_at IS NOT NULL",
            name="ck_auth_sessions_reason",
        ),
        CheckConstraint(
            "last_activity_at >= created_at AND last_activity_at < expires_at "
            "AND (revoked_at IS NULL OR last_activity_at <= revoked_at)",
            name="ck_auth_sessions_activity",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE", name="fk_auth_sessions_user"), index=True
    )
    family_id: Mapped[UUID] = mapped_column(default=uuid4, unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revocation_reason: Mapped[str | None] = mapped_column(String(255))
    last_activity_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    user: Mapped[User] = relationship()


class RefreshTokenRecord(Base):
    __tablename__ = "refresh_token_records"
    __table_args__ = (
        ForeignKeyConstraint(
            ["session_id", "family_id"],
            ["auth_sessions.id", "auth_sessions.family_id"],
            name="fk_refresh_token_session_family",
            ondelete="CASCADE",
        ),
        # Also indexes session-only lookups via the leading column.
        UniqueConstraint("session_id", "id", name="uq_refresh_token_session_id"),
        # Keep replacements within one session. NO ACTION allows whole-session
        # cascades but rejects deletion of a successor while its predecessor remains.
        ForeignKeyConstraint(
            ["session_id", "replacement_id"],
            ["refresh_token_records.session_id", "refresh_token_records.id"],
            name="fk_refresh_token_replacement",
            ondelete="NO ACTION",
        ),
        CheckConstraint("length(token_digest) = 32", name="ck_refresh_token_digest_length"),
        CheckConstraint("expires_at > issued_at", name="ck_refresh_token_expiry"),
        CheckConstraint(
            "consumed_at >= issued_at AND consumed_at < expires_at "
            "AND (revoked_at IS NULL OR consumed_at <= revoked_at)",
            name="ck_refresh_token_consumed",
        ),
        CheckConstraint("revoked_at >= issued_at", name="ck_refresh_token_revoked"),
        CheckConstraint(
            "replacement_id IS NULL OR (replacement_id <> id AND consumed_at IS NOT NULL)",
            name="ck_refresh_token_replacement",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    session_id: Mapped[UUID] = mapped_column()
    family_id: Mapped[UUID] = mapped_column(index=True)
    # Exactly 32 binary SHA-256 digest bytes of a cryptographically random identifier.
    # PostgreSQL BYTEA has no length limit, so enforce the size with a CHECK.
    token_digest: Mapped[bytes] = mapped_column(LargeBinary(32), unique=True, index=True)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    replacement_id: Mapped[UUID | None] = mapped_column(unique=True, index=True)

    auth_session: Mapped[AuthSession] = relationship()
    replacement: Mapped["RefreshTokenRecord | None"] = relationship(
        remote_side=[session_id, id], viewonly=True
    )


class AuthRateLimitBucket(Base):
    """One fixed-window counter, addressed only by a derived key digest."""

    __tablename__ = "auth_rate_limit_buckets"
    __table_args__ = (
        UniqueConstraint(
            "category",
            "key_digest",
            "window_seconds",
            "window_start",
            name="uq_auth_rate_limit_bucket_window",
        ),
        CheckConstraint("octet_length(key_digest) = 32", name="ck_auth_rate_limit_key_length"),
        CheckConstraint("window_seconds > 0", name="ck_auth_rate_limit_window_positive"),
        CheckConstraint("request_count > 0", name="ck_auth_rate_limit_count_positive"),
        CheckConstraint("expires_at > window_start", name="ck_auth_rate_limit_expiry"),
        CheckConstraint(
            "expires_at = window_start + window_seconds * INTERVAL '1 second'",
            name="ck_auth_rate_limit_window_expiry",
        ),
        Index("ix_auth_rate_limit_buckets_expires_at", "expires_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    category: Mapped[str] = mapped_column(String(32))
    key_digest: Mapped[bytes] = mapped_column(LargeBinary(32))
    window_seconds: Mapped[int] = mapped_column(Integer)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=False)
    request_count: Mapped[int] = mapped_column(default=1, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class AuthRateLimitCapacity(Base):
    """Singleton accounting row used to reserve active bucket capacity safely."""

    __tablename__ = "auth_rate_limit_capacity"
    __table_args__ = (
        CheckConstraint("id = 1", name="ck_auth_rate_limit_capacity_singleton"),
        CheckConstraint("active_bucket_count >= 0", name="ck_auth_rate_limit_capacity_nonnegative"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    active_bucket_count: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
