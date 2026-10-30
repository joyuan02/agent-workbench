"""Persist service checks without marking untested connections ready."""

import sqlalchemy as sa
from alembic import op

revision = "0019a20261030"
down_revision = "0018a20261029"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "service_connections",
        sa.Column("last_test", sa.JSON(), nullable=False, server_default="{}"),
    )


def downgrade():
    op.drop_column("service_connections", "last_test")
