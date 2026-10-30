"""Attachment originals and parsing results never overwrite committed versions."""

from sqlalchemy import JSON, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from workbench.common import new_id, now
from workbench.db import Base


class Attachment(Base):
    __tablename__ = "attachments"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    state: Mapped[str] = mapped_column(
        String(20), default="active", server_default="active", index=True
    )
    revision: Mapped[int] = mapped_column(default=1, server_default="1")
    removed_at: Mapped[float | None] = mapped_column(nullable=True)
    cleanup_keys: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    created_at: Mapped[float] = mapped_column(default=now)


class AttachmentVersion(Base):
    __tablename__ = "attachment_versions"
    __table_args__ = (UniqueConstraint("attachment_id", "version"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    attachment_id: Mapped[str] = mapped_column(ForeignKey("attachments.id"), index=True)
    version: Mapped[int]
    filename: Mapped[str] = mapped_column(String(200))
    sha256: Mapped[str] = mapped_column(String(64))
    storage_key: Mapped[str] = mapped_column(String(80))
    size: Mapped[int]
    mime: Mapped[str] = mapped_column(String(150))
    format: Mapped[str] = mapped_column(String(30))
    current_representation_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[float] = mapped_column(default=now)


class AttachmentRepresentation(Base):
    __tablename__ = "attachment_representations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    version_id: Mapped[str] = mapped_column(ForeignKey("attachment_versions.id"), index=True)
    job_id: Mapped[str] = mapped_column(String(36), index=True)
    sha256: Mapped[str] = mapped_column(String(64))
    storage_key: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(30))
    page_count: Mapped[int | None] = mapped_column(nullable=True)
    parser: Mapped[dict] = mapped_column(JSON, default=dict)
    coverage: Mapped[dict] = mapped_column(JSON, default=dict)
    warnings: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[float] = mapped_column(default=now)


class AttachmentJob(Base):
    __tablename__ = "attachment_jobs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    version_id: Mapped[str] = mapped_column(ForeignKey("attachment_versions.id"), index=True)
    status: Mapped[str] = mapped_column(String(30), default="queued", index=True)
    revision: Mapped[int] = mapped_column(default=1)
    options: Mapped[dict] = mapped_column(JSON, default=dict)
    options_hash: Mapped[str] = mapped_column(String(64))
    attempt: Mapped[int] = mapped_column(default=0)
    lease_owner: Mapped[str | None] = mapped_column(String(100), nullable=True)
    lease_token: Mapped[int] = mapped_column(default=0)
    lease_expires_at: Mapped[float | None] = mapped_column(nullable=True)
    cleanup_until: Mapped[float | None] = mapped_column(nullable=True)
    representation_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[float] = mapped_column(default=now)
    started_at: Mapped[float | None] = mapped_column(nullable=True)
    finished_at: Mapped[float | None] = mapped_column(nullable=True)


class AttachmentUpload(Base):
    __tablename__ = "attachment_uploads"
    __table_args__ = (UniqueConstraint("conversation_id", "request_key"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    request_key: Mapped[str] = mapped_column(String(120))
    request_hash: Mapped[str] = mapped_column(String(64))
    version_id: Mapped[str] = mapped_column(ForeignKey("attachment_versions.id"))


class AttachmentEvidence(Base):
    __tablename__ = "attachment_evidence"
    __table_args__ = (UniqueConstraint("attempt_id", "kind", "call_key", "source_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    attempt_id: Mapped[str] = mapped_column(ForeignKey("step_attempts.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    call_key: Mapped[str] = mapped_column(String(200), default="")
    source_id: Mapped[str] = mapped_column(String(120))
    reference: Mapped[dict] = mapped_column(JSON)
    payload: Mapped[dict] = mapped_column(JSON)
    state: Mapped[str] = mapped_column(String(20), default="prepared")
    created_at: Mapped[float] = mapped_column(default=now)
