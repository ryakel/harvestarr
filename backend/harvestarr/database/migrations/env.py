from alembic import context

from harvestarr.database.models import Base, UtcDateTime

engine = context.config.attributes["engine"]


def render_item(kind, item, _context):
    """Keep migrations independent of application code."""
    if kind == "type" and isinstance(item, UtcDateTime):
        return "sa.DateTime()"
    return False


with engine.connect() as connection:
    # SQLite changes some tables by copying and dropping them. With foreign keys on, the
    # drop would cascade and delete everything that refers to the table.
    connection.exec_driver_sql("PRAGMA foreign_keys = OFF")
    connection.commit()
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        render_as_batch=True,
        render_item=render_item,
    )
    with context.begin_transaction():
        context.run_migrations()
        if broken := connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall():
            raise RuntimeError(f"Migration left broken references: {broken[:5]}")
    connection.commit()
    connection.exec_driver_sql("PRAGMA foreign_keys = ON")
