"""Add authentication sessions, refresh-token digests and the user security version."""

import sqlalchemy as sa

from alembic import op

revision = "0002_auth_sessions"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "auth_sessions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("family_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revocation_reason", sa.String(length=255), nullable=True),
        sa.Column("last_activity_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("expires_at > created_at", name="ck_auth_sessions_expiry"),
        sa.CheckConstraint(
            "last_activity_at >= created_at AND last_activity_at < expires_at AND (revoked_at IS NULL OR last_activity_at <= revoked_at)",
            name="ck_auth_sessions_activity",
        ),
        sa.CheckConstraint(
            "revocation_reason IS NULL OR revoked_at IS NOT NULL", name="ck_auth_sessions_reason"
        ),
        sa.CheckConstraint("revoked_at >= created_at", name="ck_auth_sessions_revoked"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_auth_sessions_user", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "family_id", name="uq_auth_sessions_id_family"),
    )
    op.create_index(
        op.f("ix_auth_sessions_expires_at"), "auth_sessions", ["expires_at"], unique=False
    )
    op.create_index(op.f("ix_auth_sessions_family_id"), "auth_sessions", ["family_id"], unique=True)
    op.create_index(op.f("ix_auth_sessions_user_id"), "auth_sessions", ["user_id"], unique=False)
    op.create_table(
        "refresh_token_records",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("family_id", sa.Uuid(), nullable=False),
        sa.Column("token_digest", sa.LargeBinary(length=32), nullable=False),
        sa.Column(
            "issued_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("replacement_id", sa.Uuid(), nullable=True),
        sa.CheckConstraint(
            "consumed_at >= issued_at AND consumed_at < expires_at AND (revoked_at IS NULL OR consumed_at <= revoked_at)",
            name="ck_refresh_token_consumed",
        ),
        sa.CheckConstraint("expires_at > issued_at", name="ck_refresh_token_expiry"),
        sa.CheckConstraint("length(token_digest) = 32", name="ck_refresh_token_digest_length"),
        sa.CheckConstraint(
            "replacement_id IS NULL OR (replacement_id <> id AND consumed_at IS NOT NULL)",
            name="ck_refresh_token_replacement",
        ),
        sa.CheckConstraint("revoked_at >= issued_at", name="ck_refresh_token_revoked"),
        sa.ForeignKeyConstraint(
            ["session_id", "family_id"],
            ["auth_sessions.id", "auth_sessions.family_id"],
            name="fk_refresh_token_session_family",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["session_id", "replacement_id"],
            ["refresh_token_records.session_id", "refresh_token_records.id"],
            name="fk_refresh_token_replacement",
            ondelete="NO ACTION",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("session_id", "id", name="uq_refresh_token_session_id"),
    )
    op.create_index(
        op.f("ix_refresh_token_records_expires_at"),
        "refresh_token_records",
        ["expires_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_refresh_token_records_family_id"),
        "refresh_token_records",
        ["family_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_refresh_token_records_replacement_id"),
        "refresh_token_records",
        ["replacement_id"],
        unique=True,
    )
    op.create_index(
        op.f("ix_refresh_token_records_token_digest"),
        "refresh_token_records",
        ["token_digest"],
        unique=True,
    )
    op.add_column(
        "users",
        sa.Column("auth_version", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("users", "auth_version")
    op.drop_index(op.f("ix_refresh_token_records_token_digest"), table_name="refresh_token_records")
    op.drop_index(
        op.f("ix_refresh_token_records_replacement_id"), table_name="refresh_token_records"
    )
    op.drop_index(op.f("ix_refresh_token_records_family_id"), table_name="refresh_token_records")
    op.drop_index(op.f("ix_refresh_token_records_expires_at"), table_name="refresh_token_records")
    op.drop_table("refresh_token_records")
    op.drop_index(op.f("ix_auth_sessions_user_id"), table_name="auth_sessions")
    op.drop_index(op.f("ix_auth_sessions_family_id"), table_name="auth_sessions")
    op.drop_index(op.f("ix_auth_sessions_expires_at"), table_name="auth_sessions")
    op.drop_table("auth_sessions")
