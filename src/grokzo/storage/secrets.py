"""Encrypted secret storage (Monzo tokens) on top of the SQLite `secrets` table.

The key is derived from GROKZO_SECRET_KEY, which lives in the environment and never in the database, so a copy
of the database or a backup on its own does not reveal Monzo tokens.
"""

from __future__ import annotations

import base64
import hashlib
import json
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from grokzo.storage.db import Database


class SecretKeyMismatch(RuntimeError):
    pass


def _fernet(secret_key: str) -> Fernet:
    if len(secret_key) < 32:
        raise ValueError("GROKZO_SECRET_KEY must be at least 32 characters")
    digest = hashlib.sha256(b"grokzo-secrets-v1:" + secret_key.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


class SecretStore:
    def __init__(self, db: Database, secret_key: str) -> None:
        self._db = db
        self._f = _fernet(secret_key)

    def get_json(self, name: str) -> dict[str, Any] | None:
        blob = self._db.get_secret(name)
        if blob is None:
            return None
        try:
            return json.loads(self._f.decrypt(blob))
        except InvalidToken as e:
            raise SecretKeyMismatch(
                f"cannot decrypt secret {name!r}: GROKZO_SECRET_KEY changed since it was stored"
            ) from e

    def put_json(self, name: str, value: dict[str, Any]) -> None:
        self._db.put_secret(name, self._f.encrypt(json.dumps(value).encode()))

    def delete(self, name: str) -> None:
        self._db.delete_secret(name)
