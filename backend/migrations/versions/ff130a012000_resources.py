"""Task-scoped services, diagnostic grants and durable evidence."""

import sqlalchemy as sa
from alembic import op

revision = "ff130a012000"
down_revision = "fe120a011000"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "scenario_sessions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("config", sa.JSON(), nullable=False),
        sa.Column("config_hash", sa.String(64), nullable=False),
        sa.Column("state", sa.JSON(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("trace", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
    )
    op.create_table(
        "scenario_comparisons",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("config", sa.JSON(), nullable=False),
        sa.Column("config_hash", sa.String(64), nullable=False),
        sa.Column("results", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
    )
    op.create_table(
        "resource_waiters",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("account", sa.String(64), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
        sa.Column("expires_at", sa.Float(), nullable=False),
    )
    op.create_index("ix_resource_waiters_account", "resource_waiters", ["account"])
    with op.batch_alter_table("capability_operations") as batch:
        batch.add_column(sa.Column("parent_operation_id", sa.String(36), nullable=True))
        batch.create_foreign_key(
            "fk_capability_parent", "capability_operations", ["parent_operation_id"], ["id"]
        )
    op.add_column("messages", sa.Column("case_ids", sa.JSON(), nullable=False, server_default="[]"))
    op.create_table(
        "service_connections",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("provider", sa.String(100), nullable=False),
        sa.Column("provider_version", sa.String(30), nullable=False),
        sa.Column("config", sa.JSON(), nullable=False),
        sa.Column("encrypted_credential", sa.Text(), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
    )
    op.create_table(
        "diagnostic_cases",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "source_conversation_id",
            sa.String(36),
            sa.ForeignKey("conversations.id"),
            nullable=False,
        ),
        sa.Column("agent_id", sa.String(36), sa.ForeignKey("agents.id"), nullable=False),
        sa.Column(
            "target_conversation_id",
            sa.String(36),
            sa.ForeignKey("conversations.id"),
            nullable=False,
        ),
        sa.Column("target_run_id", sa.String(36), sa.ForeignKey("issue_runs.id"), nullable=True),
        sa.Column("categories", sa.JSON(), nullable=False),
        sa.Column("actions", sa.JSON(), nullable=False),
        sa.Column("step_ids", sa.JSON(), nullable=False),
        sa.Column("max_reads", sa.Integer(), nullable=False),
        sa.Column("used_reads", sa.Integer(), nullable=False),
        sa.Column("allow_egress", sa.Boolean(), nullable=False),
        sa.Column("expires_at", sa.Float(), nullable=False),
        sa.Column("revoked_at", sa.Float(), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
    )
    for c in ("source_conversation_id", "agent_id", "target_conversation_id"):
        op.create_index("ix_diagnostic_cases_" + c, "diagnostic_cases", [c])
    op.create_table(
        "repair_plans",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("case_id", sa.String(36), sa.ForeignKey("diagnostic_cases.id"), nullable=False),
        sa.Column("source_run_id", sa.String(36), sa.ForeignKey("issue_runs.id"), nullable=False),
        sa.Column("action", sa.String(30), nullable=False),
        sa.Column("step_key", sa.String(80), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("target_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("result", sa.JSON(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
    )
    op.create_index("ix_repair_plans_case_id", "repair_plans", ["case_id"])
    op.create_table(
        "web_sources",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "operation_id", sa.String(36), sa.ForeignKey("capability_operations.id"), nullable=False
        ),
        sa.Column("issue_run_id", sa.String(36), sa.ForeignKey("issue_runs.id"), nullable=False),
        sa.Column("step_id", sa.String(36), sa.ForeignKey("run_steps.id"), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("storage_key", sa.String(80), nullable=False),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
    )
    for c in ("operation_id", "issue_run_id", "step_id"):
        op.create_index("ix_web_sources_" + c, "web_sources", [c])


def downgrade():
    op.drop_table("scenario_comparisons")
    op.drop_table("scenario_sessions")
    op.drop_table("resource_waiters")
    with op.batch_alter_table("capability_operations") as batch:
        batch.drop_constraint("fk_capability_parent", type_="foreignkey")
        batch.drop_column("parent_operation_id")
    op.drop_table("web_sources")
    op.drop_table("repair_plans")
    op.drop_table("diagnostic_cases")
    op.drop_table("service_connections")
    op.drop_column("messages", "case_ids")
