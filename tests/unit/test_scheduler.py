import threading
from datetime import timedelta

from harvestarr.scheduler import Scheduler


class HeldScanner:
    """Stops inside scan(), before any run would be recorded."""

    def __init__(self):
        self.stopping = threading.Event()
        self.entered = threading.Event()
        self.release = threading.Event()
        self.calls = []

    def scan(self, application_id, trigger, accept_empty=False):
        self.calls.append((application_id, trigger, accept_empty))
        self.entered.set()
        self.release.wait(5)


def test_a_requested_scan_is_busy_from_request_to_finish(sessions):
    scanner = HeldScanner()
    scheduler = Scheduler(sessions, scanner, timedelta(hours=1))
    scheduler.request([7])
    scheduler.request([7])  # collapses into one
    assert scheduler.busy == {7}
    scheduler.start()
    assert scanner.entered.wait(5)
    assert scheduler.busy == {7}
    scanner.release.set()
    scheduler.stop()
    assert scheduler.busy == set()
    assert scanner.calls == [(7, "manual", False)]
