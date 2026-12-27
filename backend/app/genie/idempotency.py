"""User-bound idempotency records for Genie chat retries."""

from __future__ import annotations

import asyncio
import hashlib
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from backend.app.db import session_scope
from backend.app.deps import get_session_factory
from backend.app.errors import CommerceError
from backend.app.models import GenieIdempotencyRecord

Clock = Callable[[], datetime]
IDEMPOTENCY_KEY_PATTERN = r"^[A-Za-z0-9._:-]{8,128}$"


def _utc_now() -> datetime:
    return datetime.now(UTC)


def request_fingerprint(
    message: str,
    conversation_id: str | None,
    language_code: str | None = None,
) -> str:
    payload = f"{conversation_id or ''}\n{message}".encode()
    if language_code:
        payload = f"{conversation_id or ''}\n{message}\n{language_code}".encode()
    return hashlib.sha256(payload).hexdigest()


class IdempotencyStore:
    """Remember successful chat results for one user and idempotency key."""

    def __init__(
        self,
        *,
        ttl_minutes: int,
        max_records: int,
        clock: Clock | None = None,
        session_factory: sessionmaker[Session] | None = None,
    ) -> None:
        self.ttl_minutes = ttl_minutes
        self.max_records = max_records
        self._clock = clock or _utc_now
        self._session_factory = session_factory
        self._guard = threading.Lock()
        self._locks: dict[tuple[str, str], threading.Lock] = {}
        self._async_locks: dict[tuple[str, str], asyncio.Lock] = {}

    def lock_for(self, user_id: str, key: str) -> threading.Lock:
        record_key = (user_id, key)
        self._purge()
        with self._guard:
            lock = self._locks.get(record_key)
            if lock is None:
                lock = threading.Lock()
                self._locks[record_key] = lock
            return lock

    def async_lock_for(self, user_id: str, key: str) -> asyncio.Lock:
        record_key = (user_id, key)
        self._purge()
        with self._guard:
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
        with self._session() as session:
            row = session.get(GenieIdempotencyRecord, (user_id, key))
            if row is None:
                session.add(
                    GenieIdempotencyRecord(
                        user_id=user_id,
                        idempotency_key=key,
                        fingerprint=fingerprint,
                        conversation_id=conversation_id,
                    )
                )
                return
            row.fingerprint = fingerprint
            row.conversation_id = conversation_id

    def bound_conversation(self, user_id: str, key: str, fingerprint: str) -> str | None:
        with self._session() as session:
            row = session.get(GenieIdempotencyRecord, (user_id, key))
            if row is None or row.conversation_id is None:
                return None
            if row.fingerprint != fingerprint:
                raise CommerceError(409, "Idempotency-Key was reused with a different request")
            return row.conversation_id

    def get(self, user_id: str, key: str, fingerprint: str) -> dict | None:
        now = self._clock()
        with self._session() as session:
            self._purge_session(session, now)
            row = session.get(GenieIdempotencyRecord, (user_id, key))
            if row is None or row.response is None or row.expires_at is None:
                return None
            if row.fingerprint != fingerprint:
                raise CommerceError(409, "Idempotency-Key was reused with a different request")
            return dict(row.response)

    def save(self, user_id: str, key: str, fingerprint: str, response: dict) -> None:
        now = self._clock()
        with self._session() as session:
            self._purge_session(session, now)
            row = session.get(GenieIdempotencyRecord, (user_id, key))
            if row is None:
                row = GenieIdempotencyRecord(
                    user_id=user_id,
                    idempotency_key=key,
                    fingerprint=fingerprint,
                )
                session.add(row)
            row.fingerprint = fingerprint
            row.response = dict(response)
            row.expires_at = now + timedelta(minutes=self.ttl_minutes)
            session.flush()
            self._enforce_bound(session)

    def _purge(self) -> None:
        with self._session() as session:
            self._purge_session(session, self._clock())

    def _purge_session(self, session: Session, now: datetime) -> None:
        expired = list(
            session.scalars(
                select(GenieIdempotencyRecord).where(
                    GenieIdempotencyRecord.expires_at.is_not(None),
                    GenieIdempotencyRecord.expires_at <= now,
                )
            )
        )
        expired_keys = [(row.user_id, row.idempotency_key) for row in expired]
        if expired_keys:
            session.execute(
                delete(GenieIdempotencyRecord).where(
                    GenieIdempotencyRecord.expires_at.is_not(None),
                    GenieIdempotencyRecord.expires_at <= now,
                )
            )
            session.flush()
        with self._guard:
            for record_key in expired_keys:
                lock = self._locks.get(record_key)
                if lock is not None and not lock.locked():
                    self._locks.pop(record_key, None)
                async_lock = self._async_locks.get(record_key)
                if async_lock is not None and not async_lock.locked():
                    self._async_locks.pop(record_key, None)

    def _enforce_bound(self, session: Session) -> None:
        completed = list(
            session.scalars(
                select(GenieIdempotencyRecord).where(GenieIdempotencyRecord.response.is_not(None))
            )
        )
        overflow = len(completed) - self.max_records
        if overflow <= 0:
            return
        oldest = sorted(completed, key=lambda row: row.expires_at or datetime.min.replace(tzinfo=UTC))
        for row in oldest[:overflow]:
            row.response = None
            row.expires_at = None

    def _session(self):
        factory = self._session_factory or get_session_factory()
        return session_scope(factory)
