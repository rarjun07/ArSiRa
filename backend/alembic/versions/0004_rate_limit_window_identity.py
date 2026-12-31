"""Include the fixed-window duration in rate-limit bucket identity."""

import sqlalchemy as sa

from alembic import op

revision = "0004_rate_limit_window_identity"
down_revision = "0003_auth_rate_limit_buckets"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "auth_rate_limit_buckets",
        sa.Column("window_seconds", sa.Integer(), nullable=True),
    )
    op.execute(
        sa.text(
            "UPDATE auth_rate_limit_buckets "
            "SET window_seconds = EXTRACT(EPOCH FROM (expires_at - window_start))::integer"
        )
    )
    op.alter_column("auth_rate_limit_buckets", "window_seconds", nullable=False)
    op.drop_constraint(
        "uq_auth_rate_limit_bucket_window", "auth_rate_limit_buckets", type_="unique"
    )
    op.create_unique_constraint(
        "uq_auth_rate_limit_bucket_window",
        "auth_rate_limit_buckets",
        ["category", "key_digest", "window_seconds", "window_start"],
    )
    op.create_check_constraint(
        "ck_auth_rate_limit_window_positive", "auth_rate_limit_buckets", "window_seconds > 0"
    )
    op.create_check_constraint(
        "ck_auth_rate_limit_window_expiry",
        "auth_rate_limit_buckets",
        "expires_at = window_start + window_seconds * INTERVAL '1 second'",
    )


def downgrade() -> None:
    raise NotImplementedError("A safe rollback requires separate review.")
