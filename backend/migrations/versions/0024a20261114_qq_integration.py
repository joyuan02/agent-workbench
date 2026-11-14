"""Persist QQ connections, verified targets, and delivery receipts."""

import sqlalchemy as sa
from alembic import op

revision = "0024a20261114"
down_revision = "0023a20261113"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "qq_bots",
        sa.Column("app_id", sa.String(32), primary_key=True),
        sa.Column("label", sa.String(80), nullable=False),
        sa.Column("mode", sa.String(10), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("agent_version_id", sa.String(36), sa.ForeignKey("agent_versions.id")),
        sa.Column("encrypted_secret", sa.Text(), nullable=False),
    )
    op.create_table(
        "qq_destinations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("label", sa.String(80), nullable=False),
        sa.Column("chat_scope", sa.String(8), nullable=False),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id")),
        sa.Column("allow_start", sa.Boolean(), nullable=False),
        sa.Column("workflow_aliases", sa.JSON(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
    )
    op.create_table(
        "qq_targets",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "destination_id",
            sa.String(36),
            sa.ForeignKey("qq_destinations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "app_id",
            sa.String(32),
            sa.ForeignKey("qq_bots.app_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("chat_scope", sa.String(8), nullable=False),
        sa.Column("chat_id", sa.String(128), nullable=False),
        sa.Column("allow_publish", sa.Boolean(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("updated_at", sa.Float(), nullable=False),
        sa.UniqueConstraint("app_id", "chat_scope", "chat_id"),
        sa.UniqueConstraint("destination_id", "app_id"),
    )
    op.create_table(
        "qq_pairings",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "destination_id",
            sa.String(36),
            sa.ForeignKey("qq_destinations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "app_id",
            sa.String(32),
            sa.ForeignKey("qq_bots.app_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("code_hash", sa.String(64), unique=True, nullable=False),
        sa.Column("expires_at", sa.Float(), nullable=False),
        sa.Column("grant_access", sa.Boolean(), nullable=False),
        sa.Column("allow_publish", sa.Boolean()),
        sa.Column("chat_id", sa.String(128)),
        sa.Column("sender_id", sa.String(128)),
        sa.Column("proof", sa.String(8)),
        sa.UniqueConstraint("destination_id", "app_id"),
    )
    op.create_table(
        "qq_grants",
        sa.Column(
            "target_id",
            sa.String(36),
            sa.ForeignKey("qq_targets.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("sender_id", sa.String(128), primary_key=True),
        sa.Column(
            "conversation_id", sa.String(36), sa.ForeignKey("conversations.id", ondelete="SET NULL")
        ),
    )
    op.create_table(
        "qq_receipts",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column(
            "app_id",
            sa.String(32),
            sa.ForeignKey("qq_bots.app_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("target_id", sa.String(36), sa.ForeignKey("qq_targets.id", ondelete="CASCADE")),
        sa.Column("chat_scope", sa.String(8), nullable=False),
        sa.Column("chat_id", sa.String(128), nullable=False),
        sa.Column("sender_id", sa.String(128), nullable=False),
        sa.Column("message_id", sa.String(512), nullable=False),
        sa.Column("text", sa.Text()),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("expires_at", sa.Float(), nullable=False),
        sa.Column("run_id", sa.String(36)),
        sa.Column("execution_id", sa.String(36)),
    )
    op.create_index("ix_qq_receipts_actor", "qq_receipts", ["target_id", "sender_id"])
    op.create_index("ix_qq_receipts_delivery", "qq_receipts", ["status", "expires_at"])
    op.create_table(
        "qq_publications",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column(
            "target_id",
            sa.String(36),
            sa.ForeignKey("qq_targets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("node_key", sa.String(60), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
    )
    op.create_index("ix_qq_publications_delivery", "qq_publications", ["status", "created_at"])


def downgrade():
    for name in (
        "publications",
        "receipts",
        "grants",
        "pairings",
        "targets",
        "destinations",
        "bots",
    ):
        op.drop_table(f"qq_{name}")
