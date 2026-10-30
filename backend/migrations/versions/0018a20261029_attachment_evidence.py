"""Append-only attachment observations; historical attempts are not backfilled."""

import sqlalchemy as sa
from alembic import op

revision = "0018a20261029"
down_revision = "0017a20261029"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "attachment_evidence",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("attempt_id", sa.String(36), sa.ForeignKey("step_attempts.id"), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("call_key", sa.String(200), nullable=False),
        sa.Column("source_id", sa.String(120), nullable=False),
        sa.Column("reference", sa.JSON(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("state", sa.String(20), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
        sa.UniqueConstraint("attempt_id", "kind", "call_key", "source_id"),
    )
    op.create_index("ix_attachment_evidence_attempt_id", "attachment_evidence", ["attempt_id"])


def downgrade():
    op.drop_index("ix_attachment_evidence_attempt_id", table_name="attachment_evidence")
    op.drop_table("attachment_evidence")
