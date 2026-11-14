from sqlalchemy import JSON, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from workbench.common import new_id, now
from workbench.db import Base


class QQBot(Base):
    __tablename__ = "qq_bots"

    app_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    label: Mapped[str] = mapped_column(String(80))
    mode: Mapped[str] = mapped_column(String(10))
    enabled: Mapped[bool]
    agent_version_id: Mapped[str | None] = mapped_column(ForeignKey("agent_versions.id"))
    encrypted_secret: Mapped[str] = mapped_column(Text)


class QQDestination(Base):
    __tablename__ = "qq_destinations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    label: Mapped[str] = mapped_column(String(80))
    chat_scope: Mapped[str] = mapped_column(String(8))
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id"))
    allow_start: Mapped[bool]
    workflow_aliases: Mapped[dict] = mapped_column(JSON, default=dict)
    active: Mapped[bool]


class QQTarget(Base):
    __tablename__ = "qq_targets"
    __table_args__ = (
        UniqueConstraint("app_id", "chat_scope", "chat_id"),
        UniqueConstraint("destination_id", "app_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    destination_id: Mapped[str] = mapped_column(
        ForeignKey("qq_destinations.id", ondelete="CASCADE")
    )
    app_id: Mapped[str] = mapped_column(ForeignKey("qq_bots.app_id", ondelete="CASCADE"))
    chat_scope: Mapped[str] = mapped_column(String(8))
    chat_id: Mapped[str] = mapped_column(String(128))
    allow_publish: Mapped[bool]
    active: Mapped[bool]
    updated_at: Mapped[float] = mapped_column(default=now)


class QQPairing(Base):
    __tablename__ = "qq_pairings"
    __table_args__ = (UniqueConstraint("destination_id", "app_id"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    destination_id: Mapped[str] = mapped_column(
        ForeignKey("qq_destinations.id", ondelete="CASCADE")
    )
    app_id: Mapped[str] = mapped_column(ForeignKey("qq_bots.app_id", ondelete="CASCADE"))
    code_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[float]
    grant_access: Mapped[bool]
    allow_publish: Mapped[bool | None]
    chat_id: Mapped[str | None] = mapped_column(String(128))
    sender_id: Mapped[str | None] = mapped_column(String(128))
    proof: Mapped[str | None] = mapped_column(String(8))


class QQGrant(Base):
    __tablename__ = "qq_grants"

    target_id: Mapped[str] = mapped_column(
        ForeignKey("qq_targets.id", ondelete="CASCADE"), primary_key=True
    )
    sender_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    conversation_id: Mapped[str | None] = mapped_column(
        ForeignKey("conversations.id", ondelete="SET NULL")
    )


class QQReceipt(Base):
    __tablename__ = "qq_receipts"
    __table_args__ = (
        Index("ix_qq_receipts_actor", "target_id", "sender_id"),
        Index("ix_qq_receipts_delivery", "status", "expires_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    app_id: Mapped[str] = mapped_column(ForeignKey("qq_bots.app_id", ondelete="CASCADE"))
    target_id: Mapped[str | None] = mapped_column(ForeignKey("qq_targets.id", ondelete="CASCADE"))
    chat_scope: Mapped[str] = mapped_column(String(8))
    chat_id: Mapped[str] = mapped_column(String(128))
    sender_id: Mapped[str] = mapped_column(String(128))
    message_id: Mapped[str] = mapped_column(String(512))
    text: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20))
    expires_at: Mapped[float]
    run_id: Mapped[str | None] = mapped_column(String(36))
    execution_id: Mapped[str | None] = mapped_column(String(36))


class QQPublication(Base):
    __tablename__ = "qq_publications"
    __table_args__ = (Index("ix_qq_publications_delivery", "status", "created_at"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    target_id: Mapped[str] = mapped_column(ForeignKey("qq_targets.id", ondelete="CASCADE"))
    run_id: Mapped[str] = mapped_column(String(36))
    node_key: Mapped[str] = mapped_column(String(60))
    text: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    created_at: Mapped[float] = mapped_column(default=now)
