from alembic import command
from sqlalchemy import text

from harvestarr.database.session import _config, make_engine, migrate


def test_upgrading_keeps_everything_and_allows_nothing_new(tmp_path):
    engine = make_engine(tmp_path / "old.db")
    command.upgrade(_config(engine), "0001")
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO applications (id, kind, name, base_url, api_key, enabled, "
                "empty_library_held) VALUES (1, 'radarr', 'R', 'http://r', 'k', 1, 0)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO exclusions (application_id, scope, key, title, created_at) "
                "VALUES (1, 'item', 'tmdb:1', 'M', '2026-01-01 00:00:00')"
            )
        )
    migrate(engine)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT until FROM exclusions")).all() == [
            (None,)
        ]  # for good
        assert connection.scalar(text("SELECT allow_search FROM applications")) == 0
    engine.dispose()
