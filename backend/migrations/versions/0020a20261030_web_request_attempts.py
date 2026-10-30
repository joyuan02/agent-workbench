"""Durable web dispatch accounting; historical operations are never backfilled."""

import sqlalchemy as sa
from alembic import op

revision = "0020a20261030"
down_revision = "0019a20261030"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "web_request_attempts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "operation_id", sa.String(36), sa.ForeignKey("capability_operations.id"), nullable=False
        ),
        sa.Column("issue_run_id", sa.String(36), sa.ForeignKey("issue_runs.id"), nullable=False),
        sa.Column("step_id", sa.String(36), sa.ForeignKey("run_steps.id"), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(24), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
        sa.Column("dispatched_at", sa.Float(), nullable=True),
        sa.Column("finished_at", sa.Float(), nullable=True),
        sa.Column("retry_at", sa.Float(), nullable=True),
        sa.Column("code", sa.String(80), nullable=True),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("reported_usage", sa.JSON(), nullable=True),
        sa.UniqueConstraint("operation_id", "number"),
    )
    for field in ("operation_id", "issue_run_id", "step_id"):
        op.create_index("ix_web_request_attempts_" + field, "web_request_attempts", [field])


def downgrade():
    op.drop_table("web_request_attempts")
