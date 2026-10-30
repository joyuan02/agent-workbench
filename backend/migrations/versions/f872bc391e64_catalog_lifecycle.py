"""Retain deleted catalog entries for immutable historical snapshots.

Revision ID: f872bc391e64
Revises: e204c17bd896
"""

import sqlalchemy as sa
from alembic import op

revision = "f872bc391e64"
down_revision = "e204c17bd896"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("agents", sa.Column("deleted_at", sa.Float(), nullable=True))
    op.add_column("skill_versions", sa.Column("deleted_at", sa.Float(), nullable=True))
    op.add_column(
        "skill_versions", sa.Column("revision", sa.Integer(), nullable=False, server_default="1")
    )


def downgrade():
    op.drop_column("skill_versions", "revision")
    op.drop_column("skill_versions", "deleted_at")
    op.drop_column("agents", "deleted_at")
