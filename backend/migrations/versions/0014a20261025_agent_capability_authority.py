"""Remove the duplicate capability grants without changing agent configurations."""

import time
from uuid import uuid4

import sqlalchemy as sa
from alembic import op

revision = "0014a20261025"
down_revision = "ff130a012000"
branch_labels = None
depends_on = None

policies = sa.table(
    "agent_policies",
    sa.column("agent_id", sa.String()),
    sa.column("revision", sa.Integer()),
    sa.column("config", sa.JSON()),
    sa.column("updated_at", sa.Float()),
)
audit = sa.table(
    "audit_entries",
    sa.column("id", sa.String()),
    sa.column("actor_type", sa.String()),
    sa.column("actor_id", sa.String()),
    sa.column("action", sa.String()),
    sa.column("summary", sa.Text()),
    sa.column("details", sa.JSON()),
    sa.column("created_at", sa.Float()),
)


def upgrade():
    connection = op.get_bind()
    for row in connection.execute(sa.select(policies)).mappings().all():
        config = dict(row["config"])
        if "capability_ids" not in config:
            continue
        removed = config.pop("capability_ids")
        observed_at = time.time()
        connection.execute(
            policies.update()
            .where(policies.c.agent_id == row["agent_id"])
            .values(config=config, revision=row["revision"] + 1, updated_at=observed_at)
        )
        connection.execute(
            audit.insert().values(
                id=str(uuid4()),
                actor_type="owner",
                actor_id=None,
                action="permissions.migrate",
                summary="功能权限改由智能体配置管理",
                details={
                    "agent_id": row["agent_id"],
                    "removed_capability_ids": removed,
                    "capability_authority": "agent_config",
                    "before_revision": row["revision"],
                    "after_revision": row["revision"] + 1,
                },
                created_at=observed_at,
            )
        )


def downgrade():
    # Never resurrect obsolete grants when rolling back the schema revision.
    connection = op.get_bind()
    for row in connection.execute(sa.select(policies)).mappings().all():
        config = dict(row["config"])
        config.setdefault("capability_ids", [])
        connection.execute(
            policies.update()
            .where(policies.c.agent_id == row["agent_id"])
            .values(config=config, revision=row["revision"] + 1, updated_at=time.time())
        )
