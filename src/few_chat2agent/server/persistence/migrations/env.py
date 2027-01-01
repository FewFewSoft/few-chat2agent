"""Alembic runs inside the startup owner's transaction."""

from alembic import context


def run_migrations():
    context.configure(
        connection=context.config.attributes["connection"],
        transactional_ddl=True,
        render_as_batch=True,
    )
    with context.begin_transaction():
        context.run_migrations()


run_migrations()
