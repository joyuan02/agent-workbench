from alembic import context

from workbench import models  # noqa: F401
from workbench.config import get_settings
from workbench.db import Base, Database

config = context.config
target_metadata = Base.metadata


def migrate(connection):
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        render_as_batch=connection.dialect.name == "sqlite",
    )
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    context.configure(
        url=get_settings().resolved_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
    )
    with context.begin_transaction():
        context.run_migrations()
elif config.attributes.get("connection") is not None:
    migrate(config.attributes["connection"])
else:
    database = Database(get_settings().resolved_database_url())
    with database.engine.connect() as connection:
        migrate(connection)
    database.close()
