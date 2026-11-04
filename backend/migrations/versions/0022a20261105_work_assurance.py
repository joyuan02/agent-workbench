"""Versioned work contracts, method receipts and task review workspaces."""

import sqlalchemy as sa
from alembic import op

revision = "0022a20261105"
down_revision = "0021a20261031"
branch_labels = None
depends_on = None


def upgrade():
    for table, foreign, target in [
        ("work_notebook_revisions", "conversation_id", "conversations.id"),
        ("skill_profile_revisions", "skill_id", "skill_versions.id"),
    ]:
        op.create_table(
            table,
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column(foreign, sa.String(36), sa.ForeignKey(target), nullable=False),
            sa.Column("revision", sa.Integer(), nullable=False),
            sa.Column("data", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.Float(), nullable=False),
            sa.UniqueConstraint(foreign, "revision"),
        )
        op.create_index("ix_" + table + "_" + foreign, table, [foreign])
    op.create_table(
        "step_work_records",
        sa.Column("step_id", sa.String(36), sa.ForeignKey("run_steps.id"), primary_key=True),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
    )
    op.create_table(
        "work_tool_receipts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("step_id", sa.String(36), sa.ForeignKey("run_steps.id"), nullable=False),
        sa.Column("call_id", sa.String(200), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("result", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.UniqueConstraint("step_id", "call_id"),
    )
    op.create_index("ix_work_tool_receipts_step_id", "work_tool_receipts", ["step_id"])
    op.create_table(
        "work_comparisons",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "conversation_id", sa.String(36), sa.ForeignKey("conversations.id"), nullable=False
        ),
        sa.Column(
            "execution_id",
            sa.String(36),
            sa.ForeignKey("conversation_executions.id"),
            nullable=False,
        ),
        sa.Column("input_hash", sa.String(64), nullable=False),
        sa.Column("candidates", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
    )
    op.create_index("ix_work_comparisons_conversation_id", "work_comparisons", ["conversation_id"])


def downgrade():
    for table in [
        "work_comparisons",
        "work_tool_receipts",
        "step_work_records",
        "skill_profile_revisions",
        "work_notebook_revisions",
    ]:
        op.drop_table(table)
