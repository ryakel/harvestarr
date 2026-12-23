"""Keep credentials out of logs and stored error messages.

Adapted from stream-harvestarr app/utils.py (GPL-3.0, ryakel).
"""

import logging
import re

_API_KEY = re.compile(r"""(api[_-]?key["']?\s*[=:]\s*["']?)[^&\s,}"']+""", re.IGNORECASE)
_USERINFO = re.compile(r"(?<=://)[^/?#\s]*@")


def redact(text: object) -> str:
    return _USERINFO.sub("***@", _API_KEY.sub(r"\1***", str(text)))


class RedactingFormatter(logging.Formatter):
    """Redacts the finished line, so tracebacks are covered too."""

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


def configure_logging(level: str) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(RedactingFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=level.upper(), handlers=[handler], force=True)
    for noisy in ("httpx2", "httpcore2", "alembic.runtime.migration"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
