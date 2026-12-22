from harvestarr.core.ratelimit import AttemptLimiter


def test_attempts_are_limited_per_caller_until_the_window_passes():
    now = 0.0
    limiter = AttemptLimiter(limit=2, window=60, clock=lambda: now)
    assert limiter.attempt("a") == 0
    now = 10
    assert limiter.attempt("a") == 0
    assert limiter.attempt("a") == 50
    assert limiter.attempt("b") == 0
    now = 60  # the first attempt has expired, and refused ones never counted
    assert limiter.attempt("a") == 0
    assert limiter.attempt("a") == 10


def test_success_starts_over():
    limiter = AttemptLimiter(limit=1)
    limiter.attempt("a")
    limiter.forget("a")
    assert limiter.attempt("a") == 0
