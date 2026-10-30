from sqlalchemy import JSON, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from workbench.common import new_id, now
from workbench.db import Base


class Issue(Base):
    __tablename__ = "issues"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    task_number: Mapped[int | None] = mapped_column(unique=True, nullable=True)
    deleted_at: Mapped[float | None] = mapped_column(nullable=True)
    parent_id: Mapped[str | None] = mapped_column(ForeignKey("issues.id"), nullable=True)
    title: Mapped[str] = mapped_column(String(200))
    revision: Mapped[int] = mapped_column(default=1)
    created_at: Mapped[float] = mapped_column(default=now)


class IssueRevision(Base):
    __tablename__ = "issue_revisions"
    __table_args__ = (UniqueConstraint("issue_id", "version"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    issue_id: Mapped[str] = mapped_column(ForeignKey("issues.id"), index=True)
    version: Mapped[int]
    config: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[float] = mapped_column(default=now)


class IssueDependency(Base):
    __tablename__ = "issue_dependencies"
    __table_args__ = (UniqueConstraint("source_id", "target_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    source_id: Mapped[str] = mapped_column(ForeignKey("issues.id"), index=True)
    target_id: Mapped[str] = mapped_column(ForeignKey("issues.id"), index=True)
    output_slot: Mapped[str] = mapped_column(String(50), default="result")


class GraphRevision(Base):
    __tablename__ = "graph_revisions"
    id: Mapped[int] = mapped_column(primary_key=True)
    revision: Mapped[int] = mapped_column(default=0)


class TaskNumberCounter(Base):
    __tablename__ = "task_number_counters"
    namespace: Mapped[str] = mapped_column(String(20), primary_key=True)
    next_number: Mapped[int] = mapped_column()


class TaskLifecycleCommand(Base):
    __tablename__ = "task_lifecycle_commands"
    __table_args__ = (UniqueConstraint("conversation_id", "request_key"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"))
    request_key: Mapped[str] = mapped_column(String(120))
    request_hash: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(20))
    issue_ids: Mapped[list] = mapped_column(JSON)
    created_at: Mapped[float] = mapped_column(default=now)
