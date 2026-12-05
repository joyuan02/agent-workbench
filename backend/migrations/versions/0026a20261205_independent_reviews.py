"""Keep independent review requests tied to their exact child execution."""

import sqlalchemy as sa
from alembic import op

revision = "0026a20261205"
down_revision = "0025a20261204"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "independent_reviews",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "conversation_id", sa.String(36), sa.ForeignKey("conversations.id"), nullable=False
        ),
        sa.Column(
            "execution_id",
            sa.String(36),
            sa.ForeignKey("conversation_executions.id"),
            nullable=False,
            unique=True,
        ),
        sa.Column("request_key", sa.String(120), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
        sa.UniqueConstraint("conversation_id", "request_key", name="uq_independent_review_request"),
    )


def downgrade():
    op.drop_table("independent_reviews")
