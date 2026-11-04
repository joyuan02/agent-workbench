from sqlalchemy import JSON, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from workbench.common import new_id, now
from workbench.db import Base


class NotebookRevision(Base):
    __tablename__ = "work_notebook_revisions"
    __table_args__ = (UniqueConstraint("conversation_id", "revision"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    revision: Mapped[int]
    data: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[float] = mapped_column(default=now)


class SkillProfileRevision(Base):
    __tablename__ = "skill_profile_revisions"
    __table_args__ = (UniqueConstraint("skill_id", "revision"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    skill_id: Mapped[str] = mapped_column(ForeignKey("skill_versions.id"), index=True)
    revision: Mapped[int]
    data: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[float] = mapped_column(default=now)


class WorkRecord(Base):
    __tablename__ = "step_work_records"
    step_id: Mapped[str] = mapped_column(ForeignKey("run_steps.id"), primary_key=True)
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[float] = mapped_column(default=now)


class WorkReceipt(Base):
    __tablename__ = "work_tool_receipts"
    __table_args__ = (UniqueConstraint("step_id", "call_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    step_id: Mapped[str] = mapped_column(ForeignKey("run_steps.id"), index=True)
    call_id: Mapped[str] = mapped_column(String(200))
    request_hash: Mapped[str] = mapped_column(String(64))
    result: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(30))


class WorkComparison(Base):
    __tablename__ = "work_comparisons"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    execution_id: Mapped[str] = mapped_column(ForeignKey("conversation_executions.id"))
    input_hash: Mapped[str] = mapped_column(String(64))
    candidates: Mapped[list] = mapped_column(JSON)
    created_at: Mapped[float] = mapped_column(default=now)
