"""Scans against synthetic applications over HTTP."""

import copy

import pytest
from sqlalchemy import func, select

from harvestarr.database.models import Application, Exclusion, Finding, MediaGroup, ScanRun


def snapshot(sessions):
    """Everything a user would see, minus scan timestamps."""
    with sessions() as session:
        return {
            (f.application_id, f.key, f.resolved_at is None, f.acquisition, f.availability)
            for f in session.scalars(select(Finding))
        }, {(g.key, g.owned, g.total) for g in session.scalars(select(MediaGroup))}


def last_run(sessions):
    with sessions() as session:
        return session.scalar(select(ScanRun).order_by(ScanRun.id.desc()).limit(1))


@pytest.mark.parametrize("kind", ["radarr", "sonarr"])
def test_scan_is_idempotent_and_never_writes(connect, scanner, sessions, kind):
    server = connect(kind)
    scanner.scan(server.id, "manual")
    first = snapshot(sessions)
    assert last_run(sessions).status == "success"
    assert first[0]
    with sessions() as session:
        ids = set(session.scalars(select(Finding.id)))
    scanner.scan(server.id, "manual")
    assert snapshot(sessions) == first
    run = last_run(sessions)
    assert (run.added, run.resolved) == (0, 0)
    with sessions() as session:
        assert set(session.scalars(select(Finding.id))) == ids
    assert {method for method, _ in server.state.requests} == {"GET"}


@pytest.mark.parametrize("kind", ["radarr", "sonarr"])
@pytest.mark.parametrize("mode", ["offline", "unauthorized", "empty", "truncated-queue"])
def test_a_bad_upstream_changes_nothing(connect, scanner, sessions, kind, mode):
    server = connect(kind)
    scanner.scan(server.id, "manual")
    before = snapshot(sessions)
    server.state.mode = mode
    scanner.scan(server.id, "manual")
    assert snapshot(sessions) == before
    assert last_run(sessions).status == "failed"
    with sessions() as session:
        application = session.get(Application, server.id)
        assert application.last_error
        assert application.empty_library_held == (mode == "empty")

    server.state.mode = "none"
    scanner.scan(server.id, "manual")
    with sessions() as session:
        assert session.get(Application, server.id).last_error is None


def test_a_failed_first_scan_reports_nothing_missing(connect, scanner, sessions):
    server = connect("radarr")
    server.state.mode = "offline"
    scanner.scan(server.id, "manual")
    assert snapshot(sessions) == (set(), set())


def test_failure_partway_through_a_library_changes_nothing(connect, scanner, sessions):
    server = connect("sonarr")
    scanner.scan(server.id, "manual")
    before = snapshot(sessions)
    server.state.library["episodes"][6] = []  # a later series; earlier ones read fine
    server.state.library["episodes"][1][0]["hasFile"] = False
    scanner.scan(server.id, "manual")
    assert last_run(sessions).status == "failed"
    assert snapshot(sessions) == before


def test_an_empty_library_can_be_accepted_deliberately(connect, scanner, sessions):
    server = connect("radarr")
    scanner.scan(server.id, "manual")
    server.state.mode = "empty"
    scanner.scan(server.id, "manual", accept_empty=True)
    findings, groups = snapshot(sessions)
    assert groups == set()
    assert not any(is_open for _, _, is_open, _, _ in findings)


@pytest.mark.parametrize("mode", ["client-lost", "client-down"])
def test_unreachable_download_client_makes_queue_state_unknown(connect, scanner, sessions, mode):
    server = connect("radarr")
    server.state.mode = mode
    scanner.scan(server.id, "manual")
    with sessions() as session:
        states = set(
            session.scalars(select(Finding.acquisition).where(Finding.reason == "missingFile"))
        )
    assert states == {"unknown"}


def test_obtained_item_resolves_and_reopens_as_the_same_row(connect, scanner, sessions):
    server = connect("radarr")
    scanner.scan(server.id, "manual")
    movie = next(m for m in server.state.library["movies"] if m["title"] == "Glass Harbor")
    original = copy.deepcopy(movie)

    def row():
        with sessions() as session:
            return session.scalar(select(Finding).where(Finding.title == "Glass Harbor"))

    before = row()
    movie.update(hasFile=True, movieFileId=1)
    scanner.scan(server.id, "manual")
    assert row().resolved_at is not None
    movie.update(original)
    scanner.scan(server.id, "manual")
    after = row()
    assert (after.id, after.resolved_at, after.first_seen_at) == (
        before.id,
        None,
        before.first_seen_at,
    )


def test_interrupted_scan_is_closed_on_restart(connect, scanner, sessions):
    server = connect("radarr")
    with sessions.begin() as session:
        from harvestarr.core.time import utcnow

        session.add(
            ScanRun(
                application_id=server.id, trigger="manual", status="running", started_at=utcnow()
            )
        )
    scanner.recover_interrupted()
    assert last_run(sessions).status == "interrupted"


def test_deleting_an_application_removes_its_data(connect, scanner, sessions):
    server = connect("radarr")
    scanner.scan(server.id, "manual")
    with sessions.begin() as session:
        session.delete(session.get(Application, server.id))
    with sessions() as session:
        for table in (Finding, MediaGroup, ScanRun, Exclusion):
            assert session.scalar(select(func.count()).select_from(table)) == 0
