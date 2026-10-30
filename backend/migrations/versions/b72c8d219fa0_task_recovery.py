"""Persist the current collaboration plan and idempotent execution operations."""

import re

import sqlalchemy as sa
from alembic import op

revision = "b72c8d219fa0"
down_revision = "a5901d3f7c28"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "conversations", sa.Column("active_task_execution_id", sa.String(36), nullable=True)
    )
    op.create_table(
        "execution_commands",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "execution_id",
            sa.String(36),
            sa.ForeignKey("conversation_executions.id"),
            nullable=False,
        ),
        sa.Column("request_key", sa.String(120), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("result_execution_id", sa.String(36), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
        sa.UniqueConstraint("execution_id", "request_key"),
    )
    # Preserve the original multi-step arrangement in older workspaces, including
    # those whose later one-off message accidentally hid a failed chain. Never run it.
    connection = op.get_bind()
    conversations = sa.table(
        "conversations", sa.column("id"), sa.column("kind"), sa.column("active_task_execution_id")
    )
    executions = sa.table(
        "conversation_executions",
        sa.column("id"),
        sa.column("conversation_id"),
        sa.column("plan", sa.JSON),
        sa.column("created_at"),
        sa.column("source_message_id"),
    )
    messages = sa.table("messages", sa.column("id"), sa.column("content"))
    retry_command = re.compile(
        r"^\s*@[^\s@]+\s+(?:重试|开始(?:吧|运行|执行)?|继续(?:执行|任务)?)[。！!]?\s*$"
    )
    for item in connection.execute(
        sa.select(conversations).where(conversations.c.kind == "workspace")
    ).mappings():
        rows = connection.execute(
            sa.select(executions).where(executions.c.conversation_id == item["id"])
        ).mappings()
        work = [row for row in rows if row["plan"].get("steps")]
        if work:
            ordered = sorted(work, key=lambda row: (row["created_at"], row["id"]))
            recovered = []
            current = ordered[-1]
            for row in reversed(ordered):
                content = (
                    connection.scalar(
                        sa.select(messages.c.content).where(
                            messages.c.id == row["source_message_id"]
                        )
                    )
                    or ""
                )
                if len(row["plan"]["steps"]) == 1 and retry_command.fullmatch(content):
                    recovered.append(row)
                else:
                    current = row
                    break
            member_ids = {s["member_id"] for s in current["plan"]["steps"]}
            if any(row["plan"]["steps"][0]["member_id"] not in member_ids for row in recovered):
                current, recovered = ordered[-1], []
            for row in recovered:
                if row["id"] != current["id"]:
                    connection.execute(
                        executions.update()
                        .where(executions.c.id == row["id"])
                        .values(
                            plan={
                                **row["plan"],
                                "superseded_by": current["id"],
                                "scope": "legacy_recovery",
                            }
                        )
                    )
            connection.execute(
                conversations.update()
                .where(conversations.c.id == item["id"])
                .values(active_task_execution_id=current["id"])
            )


def downgrade():
    op.drop_table("execution_commands")
    op.drop_column("conversations", "active_task_execution_id")
