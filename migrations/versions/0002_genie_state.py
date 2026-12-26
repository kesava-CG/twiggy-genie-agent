"""Persist Genie conversations, idempotency records and the tool journal.

Revision ID: 0002_genie_state
Revises: 0001_initial_schema
Create Date: 2026-12-27

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_genie_state"
down_revision: str | Sequence[str] | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "genie_conversations",
        sa.Column("id", sa.String(length=128), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("state", sa.String(length=32), nullable=False),
        sa.Column("pending_clarification", sa.Text(), nullable=True),
        sa.Column("pending_cart_proposal", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("last_preview", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("confirmation_id", sa.String(length=36), nullable=True),
        sa.Column("reconfirmation_required", sa.Boolean(), nullable=False),
        sa.Column("last_order_id", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "state IN ('collecting', 'awaiting_clarification', 'awaiting_confirmation', "
            "'awaiting_reconfirmation', 'ordered')",
            name="ck_genie_conversations_state",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_genie_conversations_user_id", "genie_conversations", ["user_id"])
    op.create_index("ix_genie_conversations_expires_at", "genie_conversations", ["expires_at"])
    op.create_table(
        "genie_messages",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("conversation_id", sa.String(length=128), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("role IN ('user', 'assistant')", name="ck_genie_messages_role"),
        sa.CheckConstraint("position >= 0", name="ck_genie_messages_position"),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["genie_conversations.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "conversation_id",
            "position",
            name="uq_genie_messages_conversation_position",
        ),
    )
    op.create_table(
        "genie_idempotency_records",
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("conversation_id", sa.String(length=128), nullable=True),
        sa.Column("response", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("user_id", "idempotency_key"),
    )
    op.create_index(
        "ix_genie_idempotency_records_expires_at",
        "genie_idempotency_records",
        ["expires_at"],
    )
    op.create_table(
        "genie_tool_journal",
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("conversation_id", sa.String(length=128), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("call_identity", sa.Text(), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("tool_name", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('started', 'completed', 'uncertain')",
            name="ck_genie_tool_journal_status",
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["genie_conversations.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "user_id",
            "conversation_id",
            "idempotency_key",
            "call_identity",
            "fingerprint",
        ),
    )


def downgrade() -> None:
    op.drop_table("genie_tool_journal")
    op.drop_index("ix_genie_idempotency_records_expires_at", table_name="genie_idempotency_records")
    op.drop_table("genie_idempotency_records")
    op.drop_table("genie_messages")
    op.drop_index("ix_genie_conversations_expires_at", table_name="genie_conversations")
    op.drop_index("ix_genie_conversations_user_id", table_name="genie_conversations")
    op.drop_table("genie_conversations")
