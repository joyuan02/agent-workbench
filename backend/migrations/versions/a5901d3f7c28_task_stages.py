"""Task stages, owners, stable mentions and idempotent transitions.

Revision ID: a5901d3f7c28
Revises: f872bc391e64
"""

import sqlalchemy as sa
from alembic import op

revision = "a5901d3f7c28"
down_revision = "f872bc391e64"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "conversations", sa.Column("stage", sa.String(20), nullable=False, server_default="prepare")
    )
    if op.get_bind().dialect.name == "sqlite":
        op.execute(
            "ALTER TABLE conversations ADD COLUMN owner_agent_id VARCHAR(36) REFERENCES agents(id)"
        )
    else:
        op.add_column("conversations", sa.Column("owner_agent_id", sa.String(36), nullable=True))
        op.create_foreign_key(
            "fk_conversation_owner", "conversations", "agents", ["owner_agent_id"], ["id"]
        )
    op.add_column("conversations", sa.Column("active_cycle_id", sa.String(36), nullable=True))
    op.add_column(
        "conversations",
        sa.Column("description_mentions", sa.JSON(), nullable=False, server_default="[]"),
    )
    op.add_column(
        "conversations", sa.Column("run_settings", sa.JSON(), nullable=False, server_default="{}")
    )
    op.add_column(
        "conversations",
        sa.Column("last_start_hash", sa.String(64), nullable=False, server_default=""),
    )
    op.add_column(
        "conversation_members",
        sa.Column("instruction_mentions", sa.JSON(), nullable=False, server_default="[]"),
    )
    op.create_table(
        "task_cycles",
        sa.CheckConstraint("max_calls > 0 AND used_calls >= 0 AND used_calls <= max_calls"),
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "conversation_id", sa.String(36), sa.ForeignKey("conversations.id"), nullable=False
        ),
        sa.Column("max_calls", sa.Integer(), nullable=False),
        sa.Column("used_calls", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
    )
    op.create_index("ix_task_cycles_conversation_id", "task_cycles", ["conversation_id"])
    op.create_table(
        "task_transitions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "conversation_id", sa.String(36), sa.ForeignKey("conversations.id"), nullable=False
        ),
        sa.Column("request_key", sa.String(120), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("from_stage", sa.String(20), nullable=False),
        sa.Column("to_stage", sa.String(20), nullable=False),
        sa.Column("execution_ids", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
        sa.UniqueConstraint("conversation_id", "request_key"),
    )
    op.create_index("ix_task_transitions_conversation_id", "task_transitions", ["conversation_id"])
    # Existing live work continues. Completed work opens in review; idle work stays prepared.
    op.execute(
        "UPDATE conversations SET stage='running' WHERE kind='private' OR id IN (SELECT conversation_id FROM conversation_executions WHERE status IN ('queued','running','pause_requested','paused','cancel_requested'))"
    )
    op.execute(
        "UPDATE conversations SET stage='review' WHERE kind='workspace' AND stage='prepare' AND id IN (SELECT conversation_id FROM conversation_executions WHERE workflow_id IS NOT NULL)"
    )
    op.execute(
        "UPDATE conversations SET owner_agent_id=(SELECT av.agent_id FROM conversation_members cm JOIN agent_versions av ON av.id=cm.agent_version_id JOIN agents a ON a.id=av.agent_id WHERE cm.conversation_id=conversations.id AND cm.active=1 AND a.deleted_at IS NULL ORDER BY cm.alias,cm.id LIMIT 1)"
    )


def downgrade():
    op.drop_table("task_transitions")
    op.drop_table("task_cycles")
    op.drop_column("conversations", "active_cycle_id")
    op.drop_column("conversation_members", "instruction_mentions")
    for name in [
        "last_start_hash",
        "run_settings",
        "description_mentions",
        "owner_agent_id",
        "stage",
    ]:
        op.drop_column("conversations", name)
