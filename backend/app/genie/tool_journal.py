"""Per-request journal that prevents repeated side-effecting tool calls."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any, Literal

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

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._entries: dict[tuple[str, str, str, str, str], JournalEntry] = {}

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
        with self._guard:
            entry = self._entries.get(key)
            return None if entry is None else JournalEntry(**entry.__dict__)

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
        with self._guard:
            self._entries[key] = entry


def call_identity(call_id: str | None, name: str, fingerprint: str) -> str:
    if call_id:
        return call_id
    return f"{name}:{fingerprint}"
