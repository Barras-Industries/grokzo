"""Process-wide state: settings, storage, the bank provider, sync, auth and counters."""

from __future__ import annotations

import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from grokzo import __version__
from grokzo.auth.oauth import OwnerOAuthProvider
from grokzo.auth.owner import OwnerAuth
from grokzo.config import Settings
from grokzo.storage.db import Database
from grokzo.sync import SyncService


class Metrics:
    """In-memory counters for /health. Names and counts only: no arguments, amounts or merchants."""

    def __init__(self) -> None:
        self.started = time.time()
        self._lock = threading.Lock()
        self.http = Counter()
        self.tools = Counter()
        self.tool_errors = Counter()
        self.last_error: dict[str, Any] | None = None

    def http_request(self, status: int) -> None:
        with self._lock:
            self.http[f"{status // 100}xx"] += 1

    def tool_called(self, name: str) -> None:
        with self._lock:
            self.tools[name] += 1

    def tool_error(self, name: str, kind: str) -> None:
        with self._lock:
            self.tool_errors[kind] += 1
            self.last_error = {"tool": name, "kind": kind, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "uptime_s": int(time.time() - self.started),
                "http_responses": dict(self.http),
                "mcp_tool_calls": dict(self.tools),
                "mcp_tool_calls_total": sum(self.tools.values()),
                "mcp_tool_errors": dict(self.tool_errors),
                "last_error": self.last_error,
            }


@dataclass
class AppState:
    settings: Settings
    db: Database
    provider: Any  # MonzoProvider or DemoProvider (ReadOnlyBankProvider + transactions_raw)
    sync: SyncService
    oauth: OwnerOAuthProvider
    owner: OwnerAuth
    metrics: Metrics = field(default_factory=Metrics)
    version: str = __version__
    backfill: dict[str, Any] = field(default_factory=dict)  # status of the post-connect history import
