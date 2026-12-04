"""Password hashing, login tokens and brute-force protection.

- Passwords are hashed with scrypt (standard library), with a random salt per user.
- Login tokens are signed JWTs (HS256) that expire.
- LoginLimiter locks a (client, username) pair after too many failed attempts.
"""
import base64
import hashlib
import hmac
import secrets
import threading
import time
from typing import Dict, List, Optional

import jwt

MIN_PASSWORD_LENGTH = 10
_SCRYPT_N = 2 ** 14
_SCRYPT_R = 8
_SCRYPT_P = 1
_KEY_LEN = 32


class PasswordTooWeak(ValueError):
    pass


def validate_password_strength(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise PasswordTooWeak(f"Password must be at least {MIN_PASSWORD_LENGTH} characters long.")


def hash_password(password: str) -> str:
    validate_password_strength(password)
    salt = secrets.token_bytes(16)
    key = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R,
                         p=_SCRYPT_P, dklen=_KEY_LEN)
    return "scrypt${}${}${}${}${}".format(
        _SCRYPT_N, _SCRYPT_R, _SCRYPT_P,
        base64.b64encode(salt).decode(), base64.b64encode(key).decode(),
    )


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt_b64, key_b64 = stored.split("$")
        if scheme != "scrypt":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(key_b64)
        key = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=int(n), r=int(r),
                             p=int(p), dklen=len(expected))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(key, expected)


# A valid hash of a random password. Used so that a login attempt for an unknown
# user takes about as long as one for a real user (prevents user enumeration by timing).
DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


def create_token(username: str, secret: str, minutes: int, now: Optional[float] = None) -> str:
    issued = int(now if now is not None else time.time())
    payload = {"sub": username, "iat": issued, "exp": issued + minutes * 60}
    return jwt.encode(payload, secret, algorithm="HS256")


def decode_token(token: str, secret: str) -> Optional[str]:
    """Return the username if the token is valid and not expired, else None."""
    try:
        payload = jwt.decode(token, secret, algorithms=["HS256"], options={"require": ["exp", "sub"]})
    except jwt.PyJWTError:
        return None
    sub = payload.get("sub")
    return sub if isinstance(sub, str) and sub else None


class LoginLimiter:
    """Lock a key after `max_failures` failed attempts within `window` seconds.

    The dictionary is capped at `max_keys` so that an attacker cannot grow it
    without limit by trying many different usernames.
    """

    def __init__(self, max_failures: int = 5, window: int = 300, max_keys: int = 10_000):
        self.max_failures = max_failures
        self.window = window
        self.max_keys = max_keys
        self._failures: Dict[str, List[float]] = {}
        self._lock = threading.Lock()

    def _recent(self, key: str, now: float) -> List[float]:
        recent = [t for t in self._failures.get(key, []) if now - t < self.window]
        if recent:
            self._failures[key] = recent
        else:
            self._failures.pop(key, None)
        return recent

    def _drop_expired(self, now: float) -> None:
        for key in list(self._failures):
            if not any(now - t < self.window for t in self._failures[key]):
                del self._failures[key]

    def is_locked(self, key: str, now: Optional[float] = None) -> bool:
        now = time.time() if now is None else now
        with self._lock:
            return len(self._recent(key, now)) >= self.max_failures

    def record_failure(self, key: str, now: Optional[float] = None) -> None:
        now = time.time() if now is None else now
        with self._lock:
            recent = self._recent(key, now)
            recent.append(now)
            self._failures[key] = recent
            if len(self._failures) > self.max_keys:
                self._drop_expired(now)
                # Still too many: drop the oldest keys (dict keeps insertion order).
                while len(self._failures) > self.max_keys:
                    self._failures.pop(next(iter(self._failures)))

    def reset(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)
