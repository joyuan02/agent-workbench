"""Immutable imported Skill bundles and provenance, preserving existing text Skills."""

import sqlalchemy as sa
from alembic import op

revision = "c93fd0287b51"
down_revision = "b4317d2c90ef"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("skill_versions") as batch:
        batch.add_column(sa.Column("package_hash", sa.String(64), nullable=True))
        batch.add_column(sa.Column("source", sa.JSON(), nullable=False, server_default="{}"))
        batch.add_column(
            sa.Column("import_metadata", sa.JSON(), nullable=False, server_default="{}")
        )
        batch.create_unique_constraint("uq_skill_package_hash", ["package_hash"])
    op.create_table(
        "skill_files",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "skill_version_id", sa.String(36), sa.ForeignKey("skill_versions.id"), nullable=False
        ),
        sa.Column("path", sa.String(500), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("is_text", sa.Boolean(), nullable=False),
        sa.Column("data", sa.LargeBinary(), nullable=False),
        sa.UniqueConstraint("skill_version_id", "path", name="uq_skill_file_path"),
    )
    op.create_index("ix_skill_files_skill_version_id", "skill_files", ["skill_version_id"])


def downgrade():
    op.drop_table("skill_files")
    with op.batch_alter_table("skill_versions") as batch:
        batch.drop_constraint("uq_skill_package_hash", type_="unique")
        batch.drop_column("import_metadata")
        batch.drop_column("source")
        batch.drop_column("package_hash")
