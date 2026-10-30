"""Immutable binary attachment versions, representations and fenced parsing jobs."""

import sqlalchemy as sa
from alembic import op

revision = "0015a20261027"
down_revision = "0014a20261025"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "attachments",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "conversation_id", sa.String(36), sa.ForeignKey("conversations.id"), nullable=False
        ),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
    )
    op.create_index("ix_attachments_conversation_id", "attachments", ["conversation_id"])
    op.create_table(
        "attachment_versions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("attachment_id", sa.String(36), sa.ForeignKey("attachments.id"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("filename", sa.String(200), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("storage_key", sa.String(80), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("mime", sa.String(150), nullable=False),
        sa.Column("format", sa.String(30), nullable=False),
        sa.Column("current_representation_id", sa.String(36), nullable=True),
        sa.Column("created_at", sa.Float(), nullable=False),
        sa.UniqueConstraint("attachment_id", "version"),
    )
    op.create_index(
        "ix_attachment_versions_attachment_id", "attachment_versions", ["attachment_id"]
    )
    op.create_table(
        "attachment_representations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "version_id", sa.String(36), sa.ForeignKey("attachment_versions.id"), nullable=False
        ),
        sa.Column("job_id", sa.String(36), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("storage_key", sa.String(80), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column("parser", sa.JSON(), nullable=False),
        sa.Column("coverage", sa.JSON(), nullable=False),
        sa.Column("warnings", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
    )
    for column in ("version_id", "job_id"):
        op.create_index(
            "ix_attachment_representations_" + column, "attachment_representations", [column]
        )
    op.create_table(
        "attachment_jobs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "version_id", sa.String(36), sa.ForeignKey("attachment_versions.id"), nullable=False
        ),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("options", sa.JSON(), nullable=False),
        sa.Column("options_hash", sa.String(64), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("lease_owner", sa.String(100), nullable=True),
        sa.Column("lease_token", sa.Integer(), nullable=False),
        sa.Column("lease_expires_at", sa.Float(), nullable=True),
        sa.Column("representation_id", sa.String(36), nullable=True),
        sa.Column("error_code", sa.String(100), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.Float(), nullable=False),
        sa.Column("started_at", sa.Float(), nullable=True),
        sa.Column("finished_at", sa.Float(), nullable=True),
    )
    for column in ("version_id", "status"):
        op.create_index("ix_attachment_jobs_" + column, "attachment_jobs", [column])
    op.create_table(
        "attachment_uploads",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "conversation_id", sa.String(36), sa.ForeignKey("conversations.id"), nullable=False
        ),
        sa.Column("request_key", sa.String(120), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column(
            "version_id", sa.String(36), sa.ForeignKey("attachment_versions.id"), nullable=False
        ),
        sa.UniqueConstraint("conversation_id", "request_key"),
    )
    op.create_index(
        "ix_attachment_uploads_conversation_id", "attachment_uploads", ["conversation_id"]
    )


def downgrade():
    for table in (
        "attachment_uploads",
        "attachment_jobs",
        "attachment_representations",
        "attachment_versions",
        "attachments",
    ):
        op.drop_table(table)
