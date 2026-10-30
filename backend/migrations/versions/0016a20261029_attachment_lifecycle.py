"""Attachment lifecycle and parser cleanup fencing."""

import sqlalchemy as sa
from alembic import op

revision = "0016a20261029"
down_revision = "0015a20261027"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "attachments", sa.Column("state", sa.String(20), nullable=False, server_default="active")
    )
    op.add_column(
        "attachments", sa.Column("revision", sa.Integer(), nullable=False, server_default="1")
    )
    op.add_column("attachments", sa.Column("removed_at", sa.Float(), nullable=True))
    op.add_column(
        "attachments", sa.Column("cleanup_keys", sa.JSON(), nullable=False, server_default="[]")
    )
    op.create_index("ix_attachments_state", "attachments", ["state"])
    op.add_column("attachment_jobs", sa.Column("cleanup_until", sa.Float(), nullable=True))


def downgrade():
    op.drop_column("attachment_jobs", "cleanup_until")
    op.drop_index("ix_attachments_state", table_name="attachments")
    for name in ("cleanup_keys", "removed_at", "revision", "state"):
        op.drop_column("attachments", name)
