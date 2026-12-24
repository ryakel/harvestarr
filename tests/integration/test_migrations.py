from datetime import timedelta

from alembic import command
from sqlalchemy import insert, text

from harvestarr.core.time import utcnow
from harvestarr.database.models import Application, ScanRun
from harvestarr.database.session import _config, make_engine, make_sessions, migrate
from harvestarr.scheduler import Scheduler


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


def test_upgrading_scans_at_once_to_fill_the_library(tmp_path):
    engine = make_engine(tmp_path / "old.db")
    command.upgrade(_config(engine), "0013")
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO applications (id, kind, name, base_url, api_key, enabled, "
                "empty_library_held, library_size) "
                "VALUES (1, 'radarr', 'R', 'http://r', 'k', 1, 0, 5)"
            )
        )
        connection.execute(text("INSERT INTO owned_movies VALUES (1, 603)"))
        now = utcnow()
        connection.execute(
            insert(ScanRun).values(
                application_id=1, trigger="scheduled", status="success", started_at=now
            )
        )
    migrate(engine)
    scheduler = Scheduler(make_sessions(engine), None, timedelta(hours=1))
    with make_sessions(engine)() as session:
        application = session.get(Application, 1)
        assert scheduler.next_run(session, application) is None
        application.library_size = 5
        assert scheduler.next_run(session, application) == now + timedelta(hours=1)
    engine.dispose()
