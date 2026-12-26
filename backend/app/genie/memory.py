"""PostgreSQL-backed conversation memory bound to one authenticated user."""

from __future__ import annotations

import asyncio
import secrets
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, selectinload, sessionmaker

from backend.app.db import session_scope
from backend.app.deps import get_session_factory
from backend.app.errors import CommerceError
from backend.app.genie.schemas import ConversationState, MessageRole
from backend.app.models import GenieConversation, GenieMessage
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
        session_factory: sessionmaker[Session] | None = None,
    ) -> None:
        self.ttl_minutes = ttl_minutes
        self.max_messages = max_messages
        self._clock = clock or _utc_now
        self._session_factory = session_factory
        self._guard = threading.Lock()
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
        with self._session() as session:
            self._purge_expired(session, now)
            session.add(self._row_from_conversation(conversation))
        with self._guard:
            self._locks[conversation.id] = threading.Lock()
            self._async_locks[conversation.id] = asyncio.Lock()
        return deepcopy(conversation)

    def get_owned(self, conversation_id: str, user_id: str) -> Conversation:
        self._purge_expired_now()
        with self._session() as session:
            conversation = self._owned(session, conversation_id, user_id)
            return deepcopy(conversation)

    @contextmanager
    def locked(self, conversation_id: str, user_id: str) -> Iterator[Conversation]:
        lock = self._lock_for(conversation_id, user_id)
        with lock:
            with self._session() as session:
                conversation = self._owned(session, conversation_id, user_id)
            try:
                yield conversation
            finally:
                with self._session() as session:
                    current = self._load(session, conversation_id)
                    if current is not None and current.user_id == user_id:
                        self._touch(conversation)
                        self._save(session, conversation)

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
        with self._session() as session:
            conversation = self._load(session, conversation_id)
            if conversation is None:
                return None
            return deepcopy(conversation)

    def async_lock_for(self, conversation_id: str, user_id: str) -> asyncio.Lock:
        self._purge_expired_now()
        with self._session() as session:
            self._owned(session, conversation_id, user_id)
        with self._guard:
            lock = self._async_locks.get(conversation_id)
            if lock is None:
                lock = asyncio.Lock()
                self._async_locks[conversation_id] = lock
            return lock

    def _lock_for(self, conversation_id: str, user_id: str) -> threading.Lock:
        self._purge_expired_now()
        with self._session() as session:
            self._owned(session, conversation_id, user_id)
        with self._guard:
            lock = self._locks.get(conversation_id)
            if lock is None:
                lock = threading.Lock()
                self._locks[conversation_id] = lock
            return lock

    def _owned(self, session: Session, conversation_id: str, user_id: str) -> Conversation:
        conversation = self._load(session, conversation_id)
        if conversation is None or conversation.user_id != user_id:
            raise CommerceError(404, "Conversation not found")
        return conversation

    def _touch(self, conversation: Conversation) -> None:
        now = self._clock()
        conversation.updated_at = now
        conversation.expires_at = now + timedelta(minutes=self.ttl_minutes)

    def _purge_expired_now(self) -> None:
        with self._session() as session:
            self._purge_expired(session, self._clock())

    def _purge_expired(self, session: Session, now: datetime) -> None:
        expired_ids = list(
            session.scalars(
                select(GenieConversation.id).where(GenieConversation.expires_at <= now)
            )
        )
        if not expired_ids:
            return
        session.execute(delete(GenieConversation).where(GenieConversation.id.in_(expired_ids)))
        session.flush()
        with self._guard:
            for conversation_id in expired_ids:
                self._locks.pop(conversation_id, None)
                self._async_locks.pop(conversation_id, None)

    def invalidate_confirmations_for_user(self, user_id: str) -> None:
        self._purge_expired_now()
        with self._session() as session:
            conversation_ids = list(
                session.scalars(
                    select(GenieConversation.id).where(GenieConversation.user_id == user_id)
                )
            )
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
        self._purge_expired_now()
        with self._session() as session:
            conversation_ids = list(
                session.scalars(
                    select(GenieConversation.id).where(GenieConversation.user_id == user_id)
                )
            )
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

    def _session(self):
        factory = self._session_factory or get_session_factory()
        return session_scope(factory)

    def _load(self, session: Session, conversation_id: str) -> Conversation | None:
        row = session.scalar(
            select(GenieConversation)
            .options(selectinload(GenieConversation.messages))
            .where(GenieConversation.id == conversation_id)
        )
        if row is None:
            return None
        return self._conversation_from_row(row)

    def _save(self, session: Session, conversation: Conversation) -> None:
        row = session.get(GenieConversation, conversation.id)
        if row is None:
            session.add(self._row_from_conversation(conversation))
            return
        row.state = conversation.state
        row.pending_clarification = conversation.pending_clarification
        row.pending_cart_proposal = deepcopy(conversation.pending_cart_proposal)
        row.last_preview = deepcopy(conversation.last_preview)
        row.confirmation_id = conversation.confirmation_id
        row.reconfirmation_required = conversation.reconfirmation_required
        row.last_order_id = conversation.last_order_id
        row.updated_at = conversation.updated_at
        row.expires_at = conversation.expires_at
        row.messages.clear()
        session.flush()
        for position, message in enumerate(conversation.messages):
            row.messages.append(
                GenieMessage(
                    conversation_id=conversation.id,
                    position=position,
                    role=message.role,
                    content=message.content,
                    created_at=message.created_at,
                )
            )

    def _row_from_conversation(self, conversation: Conversation) -> GenieConversation:
        row = GenieConversation(
            id=conversation.id,
            user_id=conversation.user_id,
            state=conversation.state,
            pending_clarification=conversation.pending_clarification,
            pending_cart_proposal=deepcopy(conversation.pending_cart_proposal),
            last_preview=deepcopy(conversation.last_preview),
            confirmation_id=conversation.confirmation_id,
            reconfirmation_required=conversation.reconfirmation_required,
            last_order_id=conversation.last_order_id,
            created_at=conversation.created_at,
            updated_at=conversation.updated_at,
            expires_at=conversation.expires_at,
        )
        for position, message in enumerate(conversation.messages):
            row.messages.append(
                GenieMessage(
                    conversation_id=conversation.id,
                    position=position,
                    role=message.role,
                    content=message.content,
                    created_at=message.created_at,
                )
            )
        return row

    def _conversation_from_row(self, row: GenieConversation) -> Conversation:
        return Conversation(
            id=row.id,
            user_id=row.user_id,
            state=row.state,  # type: ignore[arg-type]
            messages=[
                ConversationMessage(
                    role=message.role,  # type: ignore[arg-type]
                    content=message.content,
                    created_at=message.created_at,
                )
                for message in row.messages
            ],
            pending_clarification=row.pending_clarification,
            pending_cart_proposal=deepcopy(row.pending_cart_proposal),
            last_preview=deepcopy(row.last_preview),
            confirmation_id=row.confirmation_id,
            reconfirmation_required=row.reconfirmation_required,
            last_order_id=row.last_order_id,
            created_at=row.created_at,
            updated_at=row.updated_at,
            expires_at=row.expires_at,
        )
