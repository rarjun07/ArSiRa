"""Add rate-limit bucket storage and active-capacity accounting."""

import sqlalchemy as sa

from alembic import op

revision = "0003_auth_rate_limit_buckets"
down_revision = "0002_auth_sessions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "auth_rate_limit_buckets",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("key_digest", sa.LargeBinary(length=32), nullable=False),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("request_count", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.CheckConstraint("octet_length(key_digest) = 32", name="ck_auth_rate_limit_key_length"),
        sa.CheckConstraint("request_count > 0", name="ck_auth_rate_limit_count_positive"),
        sa.CheckConstraint("expires_at > window_start", name="ck_auth_rate_limit_expiry"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "category", "key_digest", "window_start", name="uq_auth_rate_limit_bucket_window"
        ),
    )
    op.create_index(
        "ix_auth_rate_limit_buckets_expires_at",
        "auth_rate_limit_buckets",
        ["expires_at"],
        unique=False,
    )
    op.create_table(
        "auth_rate_limit_capacity",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("active_bucket_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.CheckConstraint("id = 1", name="ck_auth_rate_limit_capacity_singleton"),
        sa.CheckConstraint(
            "active_bucket_count >= 0", name="ck_auth_rate_limit_capacity_nonnegative"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.execute(
        sa.text("INSERT INTO auth_rate_limit_capacity (id, active_bucket_count) VALUES (1, 0)")
    )


def downgrade() -> None:
    raise NotImplementedError("A safe rollback requires separate review.")
