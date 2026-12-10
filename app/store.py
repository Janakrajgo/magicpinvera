from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


VALID_SCOPES = {"category", "merchant", "customer", "trigger"}


@dataclass
class StoredContext:
    version: int
    payload: dict[str, Any]
    delivered_at: datetime
    stored_at: datetime


@dataclass
class InMemoryStore:
    started_at: float = field(default_factory=time.time)
    contexts: dict[tuple[str, str], StoredContext] = field(default_factory=dict)
    conversations: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    conversation_meta: dict[str, dict[str, Any]] = field(default_factory=dict)
    used_suppression_keys: set[str] = field(default_factory=set)

    def clear(self) -> None:
        self.started_at = time.time()
        self.contexts.clear()
        self.conversations.clear()
        self.conversation_meta.clear()
        self.used_suppression_keys.clear()

    def now_utc(self) -> datetime:
        return datetime.now(timezone.utc)

    def uptime_seconds(self) -> int:
        return int(time.time() - self.started_at)

    def counts(self) -> dict[str, int]:
        counts = {scope: 0 for scope in sorted(VALID_SCOPES)}
        for scope, _ in self.contexts:
            counts[scope] += 1
        return counts

    def get_payload(self, scope: str, context_id: str | None) -> dict[str, Any] | None:
        if not context_id:
            return None
        stored = self.contexts.get((scope, context_id))
        return stored.payload if stored else None

    def put_context(
        self,
        scope: str,
        context_id: str,
        version: int,
        payload: dict[str, Any],
        delivered_at: datetime,
    ) -> tuple[bool, StoredContext | None]:
        key = (scope, context_id)
        current = self.contexts.get(key)
        if current and current.version >= version:
            return False, current
        stored = StoredContext(
            version=version,
            payload=payload,
            delivered_at=delivered_at,
            stored_at=self.now_utc(),
        )
        self.contexts[key] = stored
        return True, stored


STORE = InMemoryStore()
