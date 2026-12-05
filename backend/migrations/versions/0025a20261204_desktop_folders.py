"""Persist desktop folder permissions and imported attachment identities."""

import sqlalchemy as sa
from alembic import op

revision = "0025a20261204"
down_revision = "0024a20261114"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "desktop_folders",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("root_identity", sa.String(80), nullable=False),
        sa.Column("include_subdirectories", sa.Boolean(), nullable=False),
        sa.UniqueConstraint("project_id", "path", name="uq_desktop_folder_project_path"),
    )
    op.create_table(
        "attachment_desktop_file_bindings",
        sa.Column(
            "folder_id",
            sa.String(36),
            sa.ForeignKey("desktop_folders.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "conversation_id",
            sa.String(36),
            sa.ForeignKey("conversations.id"),
            primary_key=True,
        ),
        sa.Column("path_hash", sa.String(64), primary_key=True),
        sa.Column("attachment_id", sa.String(36), sa.ForeignKey("attachments.id"), nullable=False),
    )


def downgrade():
    op.drop_table("attachment_desktop_file_bindings")
    op.drop_table("desktop_folders")
