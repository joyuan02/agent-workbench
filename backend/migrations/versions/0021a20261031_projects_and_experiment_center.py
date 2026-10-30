"""Project organization is independent of task execution revisions."""

import sqlalchemy as sa
from alembic import op

revision = "0021a20261031"
down_revision = "0020a20261030"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "projects",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("background", sa.Text(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("archived", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
        sa.Column("updated_at", sa.Float(), nullable=False),
    )
    with op.batch_alter_table("conversations") as batch:
        batch.add_column(sa.Column("project_id", sa.String(36), nullable=True))
        batch.add_column(
            sa.Column(
                "use_project_background", sa.Boolean(), nullable=False, server_default=sa.false()
            )
        )
        batch.create_foreign_key("fk_conversations_project", "projects", ["project_id"], ["id"])
        batch.create_index("ix_conversations_project_id", ["project_id"])
    for table in ["scene_templates", "agent_experiments"]:
        columns = [
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("title", sa.String(200), nullable=False),
            sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id")),
            sa.Column("created_at", sa.Float(), nullable=False),
        ]
        if table == "scene_templates":
            columns += [
                sa.Column("kind", sa.String(20), nullable=False),
                sa.Column("definition", sa.JSON(), nullable=False),
                sa.Column("revision", sa.Integer(), nullable=False),
            ]
        else:
            columns += [
                sa.Column("config", sa.JSON(), nullable=False),
                sa.Column("config_hash", sa.String(64), nullable=False),
                sa.Column("trials", sa.JSON(), nullable=False),
            ]
        op.create_table(table, *columns)
    op.create_table(
        "experiment_links",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "conversation_id", sa.String(36), sa.ForeignKey("conversations.id"), nullable=False
        ),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("experiment_id", sa.String(36), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
    )
    op.create_index("ix_experiment_links_conversation_id", "experiment_links", ["conversation_id"])
    op.create_table(
        "experiment_submissions",
        sa.Column("key", sa.String(120), primary_key=True),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("experiment_id", sa.String(36), nullable=False),
    )


def downgrade():
    op.drop_table("experiment_submissions")
    op.drop_table("experiment_links")
    op.drop_table("agent_experiments")
    op.drop_table("scene_templates")
    with op.batch_alter_table("conversations") as batch:
        batch.drop_index("ix_conversations_project_id")
        batch.drop_constraint("fk_conversations_project", type_="foreignkey")
        batch.drop_column("use_project_background")
        batch.drop_column("project_id")
    op.drop_table("projects")
