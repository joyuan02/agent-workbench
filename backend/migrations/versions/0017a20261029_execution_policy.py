"""Freeze task-cycle execution mode; all existing cycles remain custom limited."""

import sqlalchemy as sa
from alembic import op

revision = "0017a20261029"
down_revision = "0016a20261029"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "task_cycles",
        sa.Column("execution_mode", sa.String(12), nullable=False, server_default="custom"),
    )


def downgrade():
    op.drop_column("task_cycles", "execution_mode")
