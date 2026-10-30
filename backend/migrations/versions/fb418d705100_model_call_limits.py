"""Account-level model request admission."""

import sqlalchemy as sa
from alembic import op

revision = "fb418d705100"
down_revision = "ea307c6f4090"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "issue_runs",
        sa.Column("active_elapsed_seconds", sa.Float(), nullable=False, server_default="0"),
    )
    op.add_column("issue_runs", sa.Column("last_active_at", sa.Float(), nullable=True))
    op.create_table(
        "model_call_permits",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("account", sa.String(64), nullable=False),
        sa.Column("started_at", sa.Float(), nullable=False),
        sa.Column("expires_at", sa.Float(), nullable=False),
        sa.Column("finished", sa.Boolean(), nullable=False),
        sa.Column("capacity", sa.Integer(), nullable=False),
    )
    op.create_index("ix_model_call_permits_account", "model_call_permits", ["account"])
    op.create_table(
        "model_account_cooldowns",
        sa.Column("account", sa.String(64), primary_key=True),
        sa.Column("until", sa.Float(), nullable=False),
    )


def downgrade():
    op.drop_column("issue_runs", "last_active_at")
    op.drop_column("issue_runs", "active_elapsed_seconds")
    op.drop_table("model_account_cooldowns")
    op.drop_table("model_call_permits")
