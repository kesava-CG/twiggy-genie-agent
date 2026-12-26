"""Durable journal that prevents repeated side-effecting tool calls."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy.orm import Session, sessionmaker

from backend.app.db import session_scope
from backend.app.deps import get_session_factory
from backend.app.models import GenieToolJournalEntry

JournalStatus = Literal["started", "completed", "uncertain"]


@dataclass
class JournalEntry:
    user_id: str
    conversation_id: str
    idempotency_key: str
    call_identity: str
    fingerprint: str
    tool_name: str
    status: JournalStatus
    result: dict[str, Any] | None = None


class ToolJournal:
    """Remember completed or uncertain tool calls for one user and chat retry."""

    def __init__(self, session_factory: sessionmaker[Session] | None = None) -> None:
        self._session_factory = session_factory
        self._guard = threading.Lock()

    def lookup(
        self,
        *,
        user_id: str,
        conversation_id: str,
        idempotency_key: str,
        call_identity: str,
        fingerprint: str,
    ) -> JournalEntry | None:
        key = (user_id, conversation_id, idempotency_key, call_identity, fingerprint)
        with self._guard, self._session() as session:
            row = session.get(GenieToolJournalEntry, key)
            if row is None:
                return None
            return JournalEntry(
                user_id=row.user_id,
                conversation_id=row.conversation_id,
                idempotency_key=row.idempotency_key,
                call_identity=row.call_identity,
                fingerprint=row.fingerprint,
                tool_name=row.tool_name,
                status=row.status,  # type: ignore[arg-type]
                result=None if row.result is None else dict(row.result),
            )

    def mark_started(
        self,
        *,
        user_id: str,
        conversation_id: str,
        idempotency_key: str,
        call_identity: str,
        fingerprint: str,
        tool_name: str,
    ) -> None:
        self._store(
            JournalEntry(
                user_id=user_id,
                conversation_id=conversation_id,
                idempotency_key=idempotency_key,
                call_identity=call_identity,
                fingerprint=fingerprint,
                tool_name=tool_name,
                status="started",
            )
        )

    def mark_completed(
        self,
        *,
        user_id: str,
        conversation_id: str,
        idempotency_key: str,
        call_identity: str,
        fingerprint: str,
        tool_name: str,
        result: dict[str, Any],
    ) -> None:
        self._store(
            JournalEntry(
                user_id=user_id,
                conversation_id=conversation_id,
                idempotency_key=idempotency_key,
                call_identity=call_identity,
                fingerprint=fingerprint,
                tool_name=tool_name,
                status="completed",
                result=dict(result),
            )
        )

    def mark_uncertain(
        self,
        *,
        user_id: str,
        conversation_id: str,
        idempotency_key: str,
        call_identity: str,
        fingerprint: str,
        tool_name: str,
    ) -> None:
        self._store(
            JournalEntry(
                user_id=user_id,
                conversation_id=conversation_id,
                idempotency_key=idempotency_key,
                call_identity=call_identity,
                fingerprint=fingerprint,
                tool_name=tool_name,
                status="uncertain",
            )
        )

    def _store(self, entry: JournalEntry) -> None:
        key = (
            entry.user_id,
            entry.conversation_id,
            entry.idempotency_key,
            entry.call_identity,
            entry.fingerprint,
        )
        now = datetime.now(UTC)
        with self._guard, self._session() as session:
            row = session.get(GenieToolJournalEntry, key)
            if row is None:
                session.add(
                    GenieToolJournalEntry(
                        user_id=entry.user_id,
                        conversation_id=entry.conversation_id,
                        idempotency_key=entry.idempotency_key,
                        call_identity=entry.call_identity,
                        fingerprint=entry.fingerprint,
                        tool_name=entry.tool_name,
                        status=entry.status,
                        result=None if entry.result is None else dict(entry.result),
                        updated_at=now,
                    )
                )
                return
            row.tool_name = entry.tool_name
            row.status = entry.status
            row.result = None if entry.result is None else dict(entry.result)
            row.updated_at = now

    def _session(self):
        factory = self._session_factory or get_session_factory()
        return session_scope(factory)


def call_identity(call_id: str | None, name: str, fingerprint: str) -> str:
    if call_id:
        return call_id
    return f"{name}:{fingerprint}"
