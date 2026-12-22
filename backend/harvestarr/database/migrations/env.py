from alembic import context

from harvestarr.database.models import Base, UtcDateTime

engine = context.config.attributes["engine"]


def render_item(kind, item, _context):
    """Keep migrations independent of application code."""
    if kind == "type" and isinstance(item, UtcDateTime):
        return "sa.DateTime()"
    return False


with engine.connect() as connection:
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        render_as_batch=True,
        render_item=render_item,
    )
    with context.begin_transaction():
        context.run_migrations()
