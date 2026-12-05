"""Keep reused workflow outputs linked to the step that executed originally."""

import sqlalchemy as sa
from alembic import op

revision = "0027a20261205"
down_revision = "0026a20261205"
branch_labels = None
depends_on = None

TABLE = "project_workflow_node_runs"
FOREIGN_KEY = "fk_workflow_node_reuse_origin"


def upgrade():
    with op.batch_alter_table(TABLE) as batch:
        batch.add_column(sa.Column("reused_from_node_run_id", sa.String(36), nullable=True))
        batch.create_foreign_key(FOREIGN_KEY, TABLE, ["reused_from_node_run_id"], ["id"])


def downgrade():
    with op.batch_alter_table(TABLE) as batch:
        batch.drop_constraint(FOREIGN_KEY, type_="foreignkey")
        batch.drop_column("reused_from_node_run_id")
