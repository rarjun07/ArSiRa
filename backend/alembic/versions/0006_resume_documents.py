"""Add the independent resume singleton and Media reference."""

import sqlalchemy as sa

from alembic import op

revision = "0006_resume_documents"
down_revision = "0005_about_singleton"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "resume_documents",
        sa.Column("singleton_key", sa.SmallInteger(), server_default=sa.text("1"), nullable=False),
        sa.Column("media_id", sa.Integer(), nullable=True),
        sa.Column("is_published", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("singleton_key = 1", name="ck_resume_documents_singleton_key_one"),
        sa.CheckConstraint(
            "media_id IS NOT NULL OR is_published = false",
            name="ck_resume_documents_published_requires_media",
        ),
        sa.ForeignKeyConstraint(["media_id"], ["media.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("singleton_key"),
    )


def downgrade() -> None:
    populated = op.get_bind().execute(sa.text("SELECT count(*) FROM resume_documents")).scalar_one()
    if populated:
        raise RuntimeError(
            "Cannot downgrade while a resume configuration exists. Remove the association "
            "through the Admin Dashboard first; the uploaded Media file will remain intact."
        )
    op.drop_table("resume_documents")
