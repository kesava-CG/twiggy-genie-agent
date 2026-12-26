"""In-process conversation memory bound to one authenticated user."""

from __future__ import annotations

import asyncio
import secrets
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from backend.app.errors import CommerceError
from backend.app.genie.schemas import ConversationState, MessageRole
from backend.app.redact import redact

Clock = Callable[[], datetime]


def _utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass
class ConversationMessage:
    role: MessageRole
    content: str
    created_at: datetime


@dataclass
class Conversation:
    id: str
    user_id: str
    state: ConversationState = "collecting"
    messages: list[ConversationMessage] = field(default_factory=list)
    pending_clarification: str | None = None
    pending_cart_proposal: dict | None = None
    last_preview: dict | None = None
    confirmation_id: str | None = None
    reconfirmation_required: bool = False
    last_order_id: str | None = None
    created_at: datetime = field(default_factory=_utc_now)
    updated_at: datetime = field(default_factory=_utc_now)
    expires_at: datetime = field(default_factory=_utc_now)


class ConversationStore:
    """Server-side conversations with ownership checks, TTL and per-id locks."""

    def __init__(
        self,
        *,
        ttl_minutes: int,
        max_messages: int,
        clock: Clock | None = None,
    ) -> None:
        self.ttl_minutes = ttl_minutes
        self.max_messages = max_messages
        self._clock = clock or _utc_now
        self._guard = threading.Lock()
        self._conversations: dict[str, Conversation] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._async_locks: dict[str, asyncio.Lock] = {}

    def create(self, user_id: str) -> Conversation:
        now = self._clock()
        conversation = Conversation(
            id=secrets.token_urlsafe(24),
            user_id=user_id,
            created_at=now,
            updated_at=now,
            expires_at=now + timedelta(minutes=self.ttl_minutes),
        )
        with self._guard:
            self._purge_expired_locked(now)
            self._conversations[conversation.id] = conversation
            self._locks[conversation.id] = threading.Lock()
            self._async_locks[conversation.id] = asyncio.Lock()
        return deepcopy(conversation)

    def get_owned(self, conversation_id: str, user_id: str) -> Conversation:
        with self._guard:
            conversation = self._owned_locked(conversation_id, user_id)
            return deepcopy(conversation)

    @contextmanager
    def locked(self, conversation_id: str, user_id: str) -> Iterator[Conversation]:
        lock = self._lock_for(conversation_id, user_id)
        with lock:
            with self._guard:
                conversation = self._owned_locked(conversation_id, user_id)
            try:
                yield conversation
            finally:
                with self._guard:
                    current = self._conversations.get(conversation_id)
                    if current is conversation:
                        self._touch_locked(conversation)

    def append_message(self, conversation: Conversation, role: MessageRole, content: str) -> None:
        cleaned = redact(content).strip()
        if not cleaned:
            cleaned = "[redacted]"
        conversation.messages.append(
            ConversationMessage(role=role, content=cleaned, created_at=self._clock())
        )
        overflow = len(conversation.messages) - self.max_messages
        if overflow > 0:
            del conversation.messages[:overflow]

    def apply_ordering_state(
        self,
        conversation_id: str,
        user_id: str,
        snapshot: Conversation,
    ) -> None:
        with self.locked(conversation_id, user_id) as conversation:
            conversation.state = snapshot.state
            conversation.confirmation_id = snapshot.confirmation_id
            conversation.last_preview = deepcopy(snapshot.last_preview)
            conversation.reconfirmation_required = snapshot.reconfirmation_required
            conversation.last_order_id = snapshot.last_order_id
            conversation.pending_clarification = snapshot.pending_clarification
            conversation.pending_cart_proposal = deepcopy(snapshot.pending_cart_proposal)

    def invalidate_confirmation(self, conversation: Conversation) -> None:
        conversation.confirmation_id = None
        conversation.last_preview = None
        conversation.reconfirmation_required = False
        conversation.pending_cart_proposal = None
        if conversation.state in {"awaiting_confirmation", "awaiting_reconfirmation"}:
            conversation.state = "collecting"

    def snapshot(self, conversation_id: str) -> Conversation | None:
        with self._guard:
            conversation = self._conversations.get(conversation_id)
            if conversation is None:
                return None
            return deepcopy(conversation)

    def async_lock_for(self, conversation_id: str, user_id: str) -> asyncio.Lock:
        with self._guard:
            self._owned_locked(conversation_id, user_id)
            lock = self._async_locks.get(conversation_id)
            if lock is None:
                lock = asyncio.Lock()
                self._async_locks[conversation_id] = lock
            return lock

    def _lock_for(self, conversation_id: str, user_id: str) -> threading.Lock:
        with self._guard:
            self._owned_locked(conversation_id, user_id)
            lock = self._locks.get(conversation_id)
            if lock is None:
                raise CommerceError(404, "Conversation not found")
            return lock

    def _owned_locked(self, conversation_id: str, user_id: str) -> Conversation:
        now = self._clock()
        self._purge_expired_locked(now)
        conversation = self._conversations.get(conversation_id)
        if conversation is None or conversation.user_id != user_id:
            raise CommerceError(404, "Conversation not found")
        return conversation

    def _touch_locked(self, conversation: Conversation) -> None:
        now = self._clock()
        conversation.updated_at = now
        conversation.expires_at = now + timedelta(minutes=self.ttl_minutes)

    def _purge_expired_locked(self, now: datetime) -> None:
        expired = [
            conversation_id
            for conversation_id, conversation in self._conversations.items()
            if conversation.expires_at <= now
        ]
        for conversation_id in expired:
            self._conversations.pop(conversation_id, None)
            self._locks.pop(conversation_id, None)
            self._async_locks.pop(conversation_id, None)

    def invalidate_confirmations_for_user(self, user_id: str) -> None:
        with self._guard:
            conversation_ids = [
                conversation.id
                for conversation in self._conversations.values()
                if conversation.user_id == user_id
            ]
        for conversation_id in conversation_ids:
            try:
                with self.locked(conversation_id, user_id) as conversation:
                    self.invalidate_confirmation(conversation)
            except CommerceError:
                continue

    def record_checkout_placement(
        self,
        user_id: str,
        confirmation_id: str,
        order_id: str,
    ) -> None:
        """Consume this user's pending Genie confirmation after checkout places."""
        with self._guard:
            conversation_ids = [
                conversation.id
                for conversation in self._conversations.values()
                if conversation.user_id == user_id
            ]
        for conversation_id in conversation_ids:
            try:
                with self.locked(conversation_id, user_id) as conversation:
                    pending = conversation.state in {
                        "awaiting_confirmation",
                        "awaiting_reconfirmation",
                    }
                    matched = conversation.confirmation_id == confirmation_id
                    conversation.confirmation_id = None
                    conversation.last_preview = None
                    conversation.reconfirmation_required = False
                    conversation.pending_cart_proposal = None
                    conversation.last_order_id = order_id
                    if pending or matched:
                        conversation.state = "ordered"
            except CommerceError:
                continue
