"""Stable MAC identities and recoverable task deletion."""

import sqlalchemy as sa
from alembic import op

revision = "c8106a4d2f70"
down_revision = "b72c8d219fa0"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("issues", sa.Column("task_number", sa.Integer(), nullable=True))
    op.add_column("issues", sa.Column("deleted_at", sa.Float(), nullable=True))
    op.create_index("uq_issues_task_number", "issues", ["task_number"], unique=True)
    op.create_table(
        "task_number_counters",
        sa.Column("namespace", sa.String(20), primary_key=True),
        sa.Column("next_number", sa.Integer(), nullable=False),
    )
    connection = op.get_bind()
    issues = sa.table("issues", sa.column("id"), sa.column("created_at"), sa.column("task_number"))
    count = 0
    for count, issue_id in enumerate(
        connection.scalars(sa.select(issues.c.id).order_by(issues.c.created_at, issues.c.id)),
        start=1,
    ):
        connection.execute(issues.update().where(issues.c.id == issue_id).values(task_number=count))
    op.bulk_insert(
        sa.table(
            "task_number_counters",
            sa.column("namespace", sa.String),
            sa.column("next_number", sa.Integer),
        ),
        [{"namespace": "MAC", "next_number": count + 1}],
    )
    op.create_table(
        "task_lifecycle_commands",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "conversation_id", sa.String(36), sa.ForeignKey("conversations.id"), nullable=False
        ),
        sa.Column("request_key", sa.String(120), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("action", sa.String(20), nullable=False),
        sa.Column("issue_ids", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
        sa.UniqueConstraint("conversation_id", "request_key"),
    )


def downgrade():
    op.drop_table("task_lifecycle_commands")
    op.drop_table("task_number_counters")
    op.drop_index("uq_issues_task_number", table_name="issues")
    op.drop_column("issues", "deleted_at")
    op.drop_column("issues", "task_number")
