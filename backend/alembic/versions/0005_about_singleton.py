"""Enforce the About record singleton invariant."""

import sqlalchemy as sa

from alembic import op

revision = "0005_about_singleton"
down_revision = "0004_rate_limit_window_identity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    existing_count = op.get_bind().execute(sa.text("SELECT count(*) FROM about")).scalar_one()
    if existing_count > 1:
        raise RuntimeError(
            "Cannot enforce the About singleton: found "
            f"{existing_count} existing records. Review the records and resolve duplicates "
            "manually before retrying this migration. No records were changed."
        )

    op.add_column(
        "about",
        sa.Column("singleton_key", sa.SmallInteger(), server_default=sa.text("1"), nullable=False),
    )
    op.create_check_constraint(
        "ck_about_singleton_key_one", "about", "singleton_key = 1"
    )
    op.create_unique_constraint("uq_about_singleton_key", "about", ["singleton_key"])


def downgrade() -> None:
    raise NotImplementedError("Removing the About singleton invariant requires separate review.")
