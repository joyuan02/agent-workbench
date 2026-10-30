from sqlalchemy import JSON, ForeignKey, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from workbench.common import new_id, now
from workbench.db import Base


class Agent(Base):
    __tablename__ = "agents"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(Text, default="")
    revision: Mapped[int] = mapped_column(default=1)
    deleted_at: Mapped[float | None] = mapped_column(nullable=True, default=None)
    created_at: Mapped[float] = mapped_column(default=now)


class AgentVersion(Base):
    __tablename__ = "agent_versions"
    __table_args__ = (UniqueConstraint("agent_id", "version"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id"), index=True)
    version: Mapped[int]
    config: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[float] = mapped_column(default=now)


class SkillVersion(Base):
    __tablename__ = "skill_versions"
    revision: Mapped[int] = mapped_column(default=1, server_default="1")
    deleted_at: Mapped[float | None] = mapped_column(nullable=True, default=None)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(Text, default="")
    content: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[float] = mapped_column(default=now)

    package_hash: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    source: Mapped[dict] = mapped_column(JSON, default=dict)
    import_metadata: Mapped[dict] = mapped_column(JSON, default=dict)
    files: Mapped[list["SkillFile"]] = relationship(lazy="selectin", cascade="all, delete-orphan")


class SkillFile(Base):
    __tablename__ = "skill_files"
    __table_args__ = (UniqueConstraint("skill_version_id", "path"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    skill_version_id: Mapped[str] = mapped_column(ForeignKey("skill_versions.id"), index=True)
    path: Mapped[str] = mapped_column(String(500))
    size: Mapped[int]
    content_hash: Mapped[str] = mapped_column(String(64))
    is_text: Mapped[bool]
    data: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
