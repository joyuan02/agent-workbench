"""Persist project workflow definitions, reservations, bindings and decisions."""

import sqlalchemy as sa
from alembic import op

revision = "0023a20261113"
down_revision = "0022a20261105"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "workflow_templates",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("draft_revision", sa.Integer(), nullable=False),
        sa.Column("draft_definition", sa.JSON(), nullable=False),
        sa.Column("builtin_key", sa.String(length=60), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("builtin_key"),
    )
    op.create_table(
        "workflow_template_versions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("template_id", sa.String(length=36), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("definition", sa.JSON(), nullable=False),
        sa.Column("definition_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
        sa.ForeignKeyConstraint(
            ["template_id"],
            ["workflow_templates.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("template_id", "version"),
    )
    op.create_table(
        "project_workflows",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("project_id", sa.String(length=36), nullable=False),
        sa.Column("parent_conversation_id", sa.String(length=36), nullable=True),
        sa.Column("template_version_id", sa.String(length=36), nullable=True),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("draft_revision", sa.Integer(), nullable=False),
        sa.Column("definition", sa.JSON(), nullable=False),
        sa.Column("mapping", sa.JSON(), nullable=False),
        sa.Column("role_bindings", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
        sa.ForeignKeyConstraint(
            ["parent_conversation_id"],
            ["conversations.id"],
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
        ),
        sa.ForeignKeyConstraint(
            ["template_version_id"],
            ["workflow_template_versions.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_project_workflows_project_id"), "project_workflows", ["project_id"], unique=False
    )
    op.create_table(
        "project_workflow_runs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("project_workflow_id", sa.String(length=36), nullable=False),
        sa.Column("predecessor_run_id", sa.String(length=36), nullable=True),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("stop_intent", sa.String(length=30), nullable=True),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.Column("snapshot_hash", sa.String(length=64), nullable=False),
        sa.Column("last_polled_at", sa.Float(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
        sa.Column("finished_at", sa.Float(), nullable=True),
        sa.ForeignKeyConstraint(
            ["predecessor_run_id"],
            ["project_workflow_runs.id"],
        ),
        sa.ForeignKeyConstraint(
            ["project_workflow_id"],
            ["project_workflows.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_project_workflow_runs_project_workflow_id"),
        "project_workflow_runs",
        ["project_workflow_id"],
        unique=False,
    )
    op.create_index(
        "uq_project_workflow_active",
        "project_workflow_runs",
        ["project_workflow_id"],
        unique=True,
        sqlite_where=sa.text("finished_at IS NULL"),
        postgresql_where=sa.text("finished_at IS NULL"),
    )
    op.create_table(
        "project_workflow_node_runs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("run_id", sa.String(length=36), nullable=False),
        sa.Column("node_key", sa.String(length=60), nullable=False),
        sa.Column("conversation_id", sa.String(length=36), nullable=False),
        sa.Column("planned_execution_id", sa.String(length=36), nullable=True),
        sa.Column("execution_id", sa.String(length=36), nullable=True),
        sa.Column("output_artifact_id", sa.String(length=36), nullable=True),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("reason", sa.JSON(), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.Float(), nullable=False),
        sa.Column("reservation_released_at", sa.Float(), nullable=True),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["conversations.id"],
        ),
        sa.ForeignKeyConstraint(
            ["execution_id"],
            ["conversation_executions.id"],
        ),
        sa.ForeignKeyConstraint(
            ["output_artifact_id"],
            ["artifacts.id"],
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["project_workflow_runs.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("execution_id"),
        sa.UniqueConstraint("planned_execution_id"),
        sa.UniqueConstraint("run_id", "node_key"),
    )
    op.create_index(
        op.f("ix_project_workflow_node_runs_run_id"),
        "project_workflow_node_runs",
        ["run_id"],
        unique=False,
    )
    op.create_index(
        "uq_project_workflow_task_reservation",
        "project_workflow_node_runs",
        ["conversation_id"],
        unique=True,
        sqlite_where=sa.text("reservation_released_at IS NULL"),
        postgresql_where=sa.text("reservation_released_at IS NULL"),
    )
    op.create_table(
        "project_workflow_submissions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("node_run_id", sa.String(length=36), nullable=False),
        sa.Column("kind", sa.String(length=30), nullable=False),
        sa.Column("artifact_id", sa.String(length=36), nullable=True),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
        sa.ForeignKeyConstraint(
            ["artifact_id"],
            ["artifacts.id"],
        ),
        sa.ForeignKeyConstraint(
            ["node_run_id"],
            ["project_workflow_node_runs.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("node_run_id"),
    )
    op.create_table(
        "project_workflow_bindings",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("node_run_id", sa.String(length=36), nullable=False),
        sa.Column("input_key", sa.String(length=60), nullable=False),
        sa.Column("upstream_node_id", sa.String(length=36), nullable=True),
        sa.Column("artifact_id", sa.String(length=36), nullable=True),
        sa.Column("submission_id", sa.String(length=36), nullable=True),
        sa.Column("source", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(
            ["artifact_id"],
            ["artifacts.id"],
        ),
        sa.ForeignKeyConstraint(
            ["node_run_id"],
            ["project_workflow_node_runs.id"],
        ),
        sa.ForeignKeyConstraint(
            ["submission_id"],
            ["project_workflow_submissions.id"],
        ),
        sa.ForeignKeyConstraint(
            ["upstream_node_id"],
            ["project_workflow_node_runs.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("node_run_id", "input_key"),
    )
    op.create_index(
        op.f("ix_project_workflow_bindings_artifact_id"),
        "project_workflow_bindings",
        ["artifact_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_project_workflow_bindings_node_run_id"),
        "project_workflow_bindings",
        ["node_run_id"],
        unique=False,
    )
    op.create_table(
        "project_workflow_commands",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("scope_id", sa.String(length=120), nullable=False),
        sa.Column("request_key", sa.String(length=120), nullable=False),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.Column("result", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scope_id", "request_key"),
    )
    op.create_table(
        "project_workflow_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("run_id", sa.String(length=36), nullable=False),
        sa.Column("node_key", sa.String(length=60), nullable=True),
        sa.Column("kind", sa.String(length=30), nullable=False),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["project_workflow_runs.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_project_workflow_events_run_cursor",
        "project_workflow_events",
        ["run_id", "id"],
        unique=False,
    )


def downgrade():
    op.drop_table("project_workflow_events")
    op.drop_table("project_workflow_commands")
    op.drop_table("project_workflow_bindings")
    op.drop_table("project_workflow_submissions")
    op.drop_table("project_workflow_node_runs")
    op.drop_table("project_workflow_runs")
    op.drop_table("project_workflows")
    op.drop_table("workflow_template_versions")
    op.drop_table("workflow_templates")
