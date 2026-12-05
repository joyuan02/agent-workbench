"""Conversation storage is separate from execution state and role definitions."""

from sqlalchemy import JSON, CheckConstraint, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from workbench.common import new_id, now
from workbench.db import Base


class Conversation(Base):
    __tablename__ = "conversations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    kind: Mapped[str] = mapped_column(String(20))
    issue_id: Mapped[str | None] = mapped_column(
        ForeignKey("issues.id"), unique=True, nullable=True
    )
    title: Mapped[str] = mapped_column(String(200))
    project_id: Mapped[str | None] = mapped_column(
        ForeignKey("projects.id"), nullable=True, index=True
    )
    use_project_background: Mapped[bool] = mapped_column(default=False, server_default="0")
    description: Mapped[str] = mapped_column(Text, default="")
    stage: Mapped[str] = mapped_column(String(20), default="prepare", server_default="prepare")
    active_task_execution_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    active_cycle_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    owner_agent_id: Mapped[str | None] = mapped_column(ForeignKey("agents.id"), nullable=True)
    description_mentions: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    run_settings: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    last_start_hash: Mapped[str] = mapped_column(String(64), default="", server_default="")
    revision: Mapped[int] = mapped_column(default=1)
    archived: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[float] = mapped_column(default=now)


class ConversationMember(Base):
    __tablename__ = "conversation_members"
    __table_args__ = (UniqueConstraint("conversation_id", "alias"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    agent_version_id: Mapped[str] = mapped_column(ForeignKey("agent_versions.id"))
    alias: Mapped[str] = mapped_column(String(100))
    instructions: Mapped[str] = mapped_column(Text, default="")
    instruction_mentions: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    channel_id: Mapped[str | None] = mapped_column(ForeignKey("channels.id"), nullable=True)
    active: Mapped[bool] = mapped_column(default=True)


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    role: Mapped[str] = mapped_column(String(20))
    member_id: Mapped[str | None] = mapped_column(
        ForeignKey("conversation_members.id"), nullable=True
    )
    author_name: Mapped[str] = mapped_column(String(100))
    content: Mapped[str] = mapped_column(Text)
    references: Mapped[list] = mapped_column(JSON, default=list)
    case_ids: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    artifact_id: Mapped[str | None] = mapped_column(
        ForeignKey("artifacts.id"), nullable=True, unique=True
    )
    step_id: Mapped[str | None] = mapped_column(ForeignKey("run_steps.id"), nullable=True)
    created_at: Mapped[float] = mapped_column(default=now, index=True)


class ConversationExecution(Base):
    __tablename__ = "conversation_executions"
    __table_args__ = (UniqueConstraint("conversation_id", "request_key"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    source_message_id: Mapped[str] = mapped_column(ForeignKey("messages.id"))
    workflow_id: Mapped[str | None] = mapped_column(
        ForeignKey("workflow_runs.id"), nullable=True, unique=True
    )
    plan: Mapped[dict] = mapped_column(JSON)
    inputs: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(30), default="queued", index=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    request_key: Mapped[str] = mapped_column(String(120))
    request_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[float] = mapped_column(default=now)


class Material(Base):
    __tablename__ = "conversation_materials"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    content_hash: Mapped[str] = mapped_column(String(64))
    storage_key: Mapped[str] = mapped_column(String(80))
    created_at: Mapped[float] = mapped_column(default=now)


class IndependentReview(Base):
    __tablename__ = "independent_reviews"
    __table_args__ = (
        UniqueConstraint("conversation_id", "request_key", name="uq_independent_review_request"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"))
    execution_id: Mapped[str] = mapped_column(ForeignKey("conversation_executions.id"), unique=True)
    request_key: Mapped[str] = mapped_column(String(120))
    request_hash: Mapped[str] = mapped_column(String(64))
    snapshot: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[float] = mapped_column(default=now)


class TaskTransition(Base):
    __tablename__ = "task_transitions"
    __table_args__ = (UniqueConstraint("conversation_id", "request_key"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    request_key: Mapped[str] = mapped_column(String(120))
    request_hash: Mapped[str] = mapped_column(String(64))
    from_stage: Mapped[str] = mapped_column(String(20))
    to_stage: Mapped[str] = mapped_column(String(20))
    execution_ids: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[float] = mapped_column(default=now)


class TaskCycle(Base):
    __tablename__ = "task_cycles"
    __table_args__ = (
        CheckConstraint("max_calls > 0 AND used_calls >= 0 AND used_calls <= max_calls"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    max_calls: Mapped[int]
    execution_mode: Mapped[str] = mapped_column(
        String(12), default="custom", server_default="custom"
    )
    used_calls: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[float] = mapped_column(default=now)


class ExecutionCommand(Base):
    __tablename__ = "execution_commands"
    __table_args__ = (UniqueConstraint("execution_id", "request_key"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    execution_id: Mapped[str] = mapped_column(ForeignKey("conversation_executions.id"))
    request_key: Mapped[str] = mapped_column(String(120))
    request_hash: Mapped[str] = mapped_column(String(64))
    result_execution_id: Mapped[str] = mapped_column(String(36))
    created_at: Mapped[float] = mapped_column(default=now)
