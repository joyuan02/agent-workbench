from sqlalchemy import JSON, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from workbench.common import new_id, now
from workbench.db import Base


class DeliveryDraft(Base):
    __tablename__ = "delivery_drafts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    step_id: Mapped[str] = mapped_column(ForeignKey("run_steps.id"), index=True)
    attempt_id: Mapped[str] = mapped_column(ForeignKey("step_attempts.id"), unique=True)
    content_hash: Mapped[str] = mapped_column(String(64))
    storage_key: Mapped[str] = mapped_column(String(80))
    state: Mapped[str] = mapped_column(String(30))
    created_at: Mapped[float] = mapped_column(default=now)


class DeliveryCommand(Base):
    __tablename__ = "delivery_commands"
    __table_args__ = (UniqueConstraint("step_id", "request_key"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    step_id: Mapped[str] = mapped_column(ForeignKey("run_steps.id"))
    request_key: Mapped[str] = mapped_column(String(120))
    request_hash: Mapped[str] = mapped_column(String(64))
    artifact_id: Mapped[str] = mapped_column(ForeignKey("artifacts.id"))
    created_at: Mapped[float] = mapped_column(default=now)


class ReviewNote(Base):
    __tablename__ = "review_notes"
    __table_args__ = (UniqueConstraint("conversation_id", "request_key"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    request_key: Mapped[str] = mapped_column(String(120))
    request_hash: Mapped[str] = mapped_column(String(64))
    source_message_id: Mapped[str] = mapped_column(ForeignKey("messages.id"))
    source_artifact_id: Mapped[str | None] = mapped_column(
        ForeignKey("artifacts.id"), nullable=True
    )
    source_hash: Mapped[str] = mapped_column(String(64))
    target_agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id"), index=True)
    target_step_id: Mapped[str | None] = mapped_column(ForeignKey("run_steps.id"), nullable=True)
    delivered_step_id: Mapped[str | None] = mapped_column(ForeignKey("run_steps.id"), nullable=True)
    delivered_attempt_id: Mapped[str | None] = mapped_column(
        ForeignKey("step_attempts.id"), nullable=True
    )
    body: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(30), default="queued")
    created_at: Mapped[float] = mapped_column(default=now)
    delivered_at: Mapped[float | None] = mapped_column(nullable=True)


class EvidenceAnnotation(Base):
    __tablename__ = "evidence_annotations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    artifact_id: Mapped[str] = mapped_column(ForeignKey("artifacts.id"), index=True)
    kind: Mapped[str] = mapped_column(String(30))
    text: Mapped[str] = mapped_column(Text)
    basis: Mapped[str] = mapped_column(Text)
    calculation: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[float] = mapped_column(default=now)
