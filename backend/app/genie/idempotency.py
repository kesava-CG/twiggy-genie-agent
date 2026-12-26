"""User-bound idempotency records for Genie chat retries."""

from __future__ import annotations

import asyncio
import hashlib
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from backend.app.errors import CommerceError

Clock = Callable[[], datetime]
IDEMPOTENCY_KEY_PATTERN = r"^[A-Za-z0-9._:-]{8,128}$"


def _utc_now() -> datetime:
    return datetime.now(UTC)


def request_fingerprint(message: str, conversation_id: str | None) -> str:
    payload = f"{conversation_id or ''}\n{message}".encode()
    return hashlib.sha256(payload).hexdigest()


@dataclass
class IdempotencyRecord:
    user_id: str
    key: str
    fingerprint: str
    response: dict
    expires_at: datetime


class IdempotencyStore:
    """Remember successful chat results for one user and idempotency key."""

    def __init__(
        self,
        *,
        ttl_minutes: int,
        max_records: int,
        clock: Clock | None = None,
    ) -> None:
        self.ttl_minutes = ttl_minutes
        self.max_records = max_records
        self._clock = clock or _utc_now
        self._guard = threading.Lock()
        self._records: dict[tuple[str, str], IdempotencyRecord] = {}
        self._locks: dict[tuple[str, str], threading.Lock] = {}
        self._async_locks: dict[tuple[str, str], asyncio.Lock] = {}
        self._bindings: dict[tuple[str, str], tuple[str, str]] = {}

    def lock_for(self, user_id: str, key: str) -> threading.Lock:
        record_key = (user_id, key)
        with self._guard:
            self._purge_locked(self._clock())
            lock = self._locks.get(record_key)
            if lock is None:
                lock = threading.Lock()
                self._locks[record_key] = lock
            return lock

    def async_lock_for(self, user_id: str, key: str) -> asyncio.Lock:
        record_key = (user_id, key)
        with self._guard:
            self._purge_locked(self._clock())
            lock = self._async_locks.get(record_key)
            if lock is None:
                lock = asyncio.Lock()
                self._async_locks[record_key] = lock
            return lock

    def bind_conversation(
        self,
        user_id: str,
        key: str,
        fingerprint: str,
        conversation_id: str,
    ) -> None:
        with self._guard:
            self._bindings[(user_id, key)] = (fingerprint, conversation_id)

    def bound_conversation(self, user_id: str, key: str, fingerprint: str) -> str | None:
        with self._guard:
            bound = self._bindings.get((user_id, key))
            if bound is None:
                return None
            stored_fingerprint, conversation_id = bound
            if stored_fingerprint != fingerprint:
                raise CommerceError(409, "Idempotency-Key was reused with a different request")
            return conversation_id

    def get(self, user_id: str, key: str, fingerprint: str) -> dict | None:
        with self._guard:
            self._purge_locked(self._clock())
            record = self._records.get((user_id, key))
            if record is None:
                return None
            if record.fingerprint != fingerprint:
                raise CommerceError(409, "Idempotency-Key was reused with a different request")
            return dict(record.response)

    def save(self, user_id: str, key: str, fingerprint: str, response: dict) -> None:
        now = self._clock()
        record = IdempotencyRecord(
            user_id=user_id,
            key=key,
            fingerprint=fingerprint,
            response=dict(response),
            expires_at=now + timedelta(minutes=self.ttl_minutes),
        )
        with self._guard:
            self._purge_locked(now)
            self._records[(user_id, key)] = record
            self._enforce_bound_locked()

    def _purge_locked(self, now: datetime) -> None:
        expired = [
            record_key
            for record_key, record in self._records.items()
            if record.expires_at <= now
        ]
        for record_key in expired:
            self._records.pop(record_key, None)
            self._bindings.pop(record_key, None)
            if record_key in self._locks and not self._locks[record_key].locked():
                self._locks.pop(record_key, None)
            async_lock = self._async_locks.get(record_key)
            if async_lock is not None and not async_lock.locked():
                self._async_locks.pop(record_key, None)

    def _enforce_bound_locked(self) -> None:
        overflow = len(self._records) - self.max_records
        if overflow <= 0:
            return
        oldest = sorted(self._records.items(), key=lambda item: item[1].expires_at)
        for record_key, _record in oldest[:overflow]:
            self._records.pop(record_key, None)
