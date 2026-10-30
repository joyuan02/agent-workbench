"""Versioned model connection channels with encrypted credentials."""

import sqlalchemy as sa
from alembic import op

revision = "a28e1b8c04f7"
down_revision = "d60aab9ed440"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "channels",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
    )
    op.create_table(
        "channel_versions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("channel_id", sa.String(36), sa.ForeignKey("channels.id"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("config", sa.JSON(), nullable=False),
        sa.Column("encrypted_api_key", sa.Text(), nullable=True),
        sa.Column("last_test", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.Float(), nullable=False),
        sa.UniqueConstraint("channel_id", "version"),
    )
    op.create_index("ix_channel_versions_channel_id", "channel_versions", ["channel_id"])


def downgrade():
    op.drop_index("ix_channel_versions_channel_id", table_name="channel_versions")
    op.drop_table("channel_versions")
    op.drop_table("channels")
