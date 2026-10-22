"""Only online, explicitly selected, DELETE-mode migrations are supported."""

from alembic import context

from network_monitoring.infrastructure.persistence.database import create_sqlite_engine
from network_monitoring.infrastructure.persistence.models import metadata

if context.is_offline_mode():
    raise RuntimeError("Offline migration is disabled: connection PRAGMAs must be verified")

path = context.config.attributes.get("database_path") or context.get_x_argument(as_dictionary=True).get("database")
if not path:
    raise RuntimeError("Supply -x database=PATH; no implicit application database")
engine = create_sqlite_engine(path)
try:
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=metadata,
                          transactional_ddl=True, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()
finally:
    engine.dispose()
