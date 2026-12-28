"""Keeps swapped tokens in memory, so that not every tool call needs a new swap."""

import hashlib
import threading
import time
from collections import OrderedDict

CACHE_SIZE = 1000


class TokenCache:
    """Each token is stored under everything it depends on, such as the user's token and scopes.

    The key is stored as a hash, so the cache holds no user tokens. Always include the user's
    token in it, or one user gets another's access.
    """

    def __init__(self) -> None:
        self._tokens: OrderedDict[str, tuple[str, float]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, *key: str) -> str | None:
        with self._lock:
            token, good_until = self._tokens.get(_hash(key), ("", 0.0))
        return token if time.time() < good_until else None

    def put(self, token: str, expires_in: int, *key: str) -> None:
        # Stop using a token a little early, so that it does not expire on its way.
        good_until = time.time() + expires_in - min(300, expires_in // 2)
        with self._lock:
            self._tokens[_hash(key)] = (token, good_until)
            while len(self._tokens) > CACHE_SIZE:
                self._tokens.popitem(last=False)

    def drop(self, *key: str) -> None:
        with self._lock:
            self._tokens.pop(_hash(key), None)


def _hash(key: tuple[str, ...]) -> str:
    return hashlib.sha256("\n".join(key).encode()).hexdigest()
