"""Independent capability settings and durable operation receipts. No old rows rewritten."""

import sqlalchemy as sa
from alembic import op

revision = "fe120a011000"
down_revision = "fb418d705100"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "evaluation_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("config", sa.JSON(), nullable=False),
        sa.Column("config_hash", sa.String(64), nullable=False),
        sa.Column("results", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
    )
    op.create_table(
        "capability_settings",
        sa.Column("id", sa.String(100), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("provider_version", sa.String(30), nullable=True),
        sa.Column("updated_at", sa.Float(), nullable=False),
    )
    op.create_table(
        "capability_operations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("issue_run_id", sa.String(36), sa.ForeignKey("issue_runs.id"), nullable=False),
        sa.Column("step_id", sa.String(36), sa.ForeignKey("run_steps.id"), nullable=False),
        sa.Column("attempt_id", sa.String(36), sa.ForeignKey("step_attempts.id"), nullable=False),
        sa.Column("call_id", sa.String(160), nullable=False),
        sa.Column("capability_id", sa.String(100), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.Column("arguments", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("result", sa.JSON(), nullable=False),
        sa.Column("storage_key", sa.Text(), nullable=True),
        sa.Column("content_hash", sa.String(64), nullable=True),
        sa.Column("created_at", sa.Float(), nullable=False),
        sa.Column("finished_at", sa.Float(), nullable=True),
        sa.UniqueConstraint("attempt_id", "call_id"),
    )
    for column in ("issue_run_id", "step_id", "attempt_id"):
        op.create_index("ix_capability_operations_" + column, "capability_operations", [column])


def downgrade():
    op.drop_table("evaluation_runs")
    op.drop_table("capability_operations")
    op.drop_table("capability_settings")
