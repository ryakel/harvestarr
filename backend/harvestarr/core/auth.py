"""Login, session cookies and the API key.

Browsers get a signed HttpOnly cookie; scripts and monitors send X-Api-Key.
"""

import base64
import hashlib
import hmac
import secrets
import time

from sqlalchemy.orm import Session

from ..database.models import AuthState

COOKIE = "harvestarr_session"
SESSION_SECONDS = 30 * 24 * 3600
_SCRYPT = {"n": 2**15, "r": 8, "p": 1, "maxmem": 64 * 1024 * 1024}


def get_auth(session: Session) -> AuthState:
    state = session.get(AuthState, 1)
    if state is None:
        state = AuthState(id=1, api_key=secrets.token_hex(16), session_secret=secrets.token_hex(32))
        session.add(state)
        session.commit()
    return state


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
    return f"{base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def verify_password(password: str, stored: str) -> bool:
    salt, digest = (base64.b64decode(part) for part in stored.split("$"))
    return hmac.compare_digest(hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT), digest)


def _sign(state: AuthState, expires: str) -> str:
    # The password hash is part of the key, so changing it ends every session.
    key = (state.session_secret + (state.password_hash or "")).encode()
    return hmac.new(key, expires.encode(), hashlib.sha256).hexdigest()


def issue_session(state: AuthState) -> str:
    expires = str(int(time.time()) + SESSION_SECONDS)
    return f"{expires}.{_sign(state, expires)}"


def session_valid(state: AuthState, token: str | None) -> bool:
    if not token or state.password_hash is None:
        return False
    expires, _, signature = token.partition(".")
    if not hmac.compare_digest(signature.encode(), _sign(state, expires).encode()):
        return False
    return int(expires) > time.time()


def api_key_valid(state: AuthState, key: str | None) -> bool:
    return bool(key) and hmac.compare_digest(key.encode(), state.api_key.encode())
