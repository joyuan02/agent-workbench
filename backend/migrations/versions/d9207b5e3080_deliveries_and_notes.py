"""Versioned deliverables, cached public drafts and explicit review notes."""

import sqlalchemy as sa
from alembic import op

revision = "d9207b5e3080"
down_revision = "c8106a4d2f70"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table(
        "artifacts", naming_convention={"uq": "uq_%(table_name)s_%(column_0_name)s"}
    ) as batch:
        batch.drop_constraint("uq_artifacts_producer_step_id", type_="unique")
        batch.add_column(sa.Column("version", sa.Integer(), nullable=False, server_default="1"))
        batch.add_column(
            sa.Column("is_current", sa.Boolean(), nullable=False, server_default=sa.true())
        )
        batch.add_column(sa.Column("supersedes_id", sa.String(36), nullable=True))
        batch.create_foreign_key("fk_artifact_supersedes", "artifacts", ["supersedes_id"], ["id"])
        batch.create_unique_constraint("uq_artifact_step_version", ["producer_step_id", "version"])
    op.create_index(
        "uq_artifact_current_step",
        "artifacts",
        ["producer_step_id"],
        unique=True,
        sqlite_where=sa.text("is_current = 1"),
        postgresql_where=sa.text("is_current = true"),
    )
    op.add_column(
        "run_steps", sa.Column("input_bindings", sa.JSON(), nullable=False, server_default="{}")
    )
    op.add_column(
        "run_steps", sa.Column("delivery_repairs", sa.Integer(), nullable=False, server_default="0")
    )
    with op.batch_alter_table(
        "messages", naming_convention={"uq": "uq_%(table_name)s_%(column_0_name)s"}
    ) as batch:
        batch.drop_constraint("uq_messages_step_id", type_="unique")
        batch.create_unique_constraint("uq_messages_artifact_id", ["artifact_id"])
    op.create_table(
        "delivery_drafts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "step_id", sa.String(36), sa.ForeignKey("run_steps.id"), nullable=False, index=True
        ),
        sa.Column(
            "attempt_id",
            sa.String(36),
            sa.ForeignKey("step_attempts.id"),
            nullable=False,
            unique=True,
        ),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("storage_key", sa.String(80), nullable=False),
        sa.Column("state", sa.String(30), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
    )
    op.create_table(
        "review_notes",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "conversation_id",
            sa.String(36),
            sa.ForeignKey("conversations.id"),
            nullable=False,
            index=True,
        ),
        sa.Column("request_key", sa.String(120), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("source_message_id", sa.String(36), sa.ForeignKey("messages.id"), nullable=False),
        sa.Column(
            "source_artifact_id", sa.String(36), sa.ForeignKey("artifacts.id"), nullable=True
        ),
        sa.Column("source_hash", sa.String(64), nullable=False),
        sa.Column(
            "target_agent_id", sa.String(36), sa.ForeignKey("agents.id"), nullable=False, index=True
        ),
        sa.Column("target_step_id", sa.String(36), sa.ForeignKey("run_steps.id"), nullable=True),
        sa.Column("delivered_step_id", sa.String(36), sa.ForeignKey("run_steps.id"), nullable=True),
        sa.Column(
            "delivered_attempt_id", sa.String(36), sa.ForeignKey("step_attempts.id"), nullable=True
        ),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
        sa.Column("delivered_at", sa.Float(), nullable=True),
        sa.UniqueConstraint("conversation_id", "request_key"),
    )
    op.create_table(
        "evidence_annotations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "artifact_id", sa.String(36), sa.ForeignKey("artifacts.id"), nullable=False, index=True
        ),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("basis", sa.Text(), nullable=False),
        sa.Column("calculation", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
    )
    op.create_table(
        "delivery_commands",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("step_id", sa.String(36), sa.ForeignKey("run_steps.id"), nullable=False),
        sa.Column("request_key", sa.String(120), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("artifact_id", sa.String(36), sa.ForeignKey("artifacts.id"), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
        sa.UniqueConstraint("step_id", "request_key"),
    )


def downgrade():
    raise RuntimeError(
        "Delivery versions preserve references; restore a pre-upgrade backup to downgrade."
    )
