from sqlalchemy import JSON, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from workbench.common import new_id, now
from workbench.db import Base


class ExperimentRun(Base):
    __tablename__ = "experiment_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    title: Mapped[str] = mapped_column(String(200))
    config: Mapped[dict] = mapped_column(JSON)
    config_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(30), default="queued", index=True)
    lease_owner: Mapped[str | None] = mapped_column(String(60), nullable=True)
    lease_token: Mapped[int] = mapped_column(default=0)
    lease_expires_at: Mapped[float | None] = mapped_column(nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[float] = mapped_column(default=now)
    finished_at: Mapped[float | None] = mapped_column(nullable=True)


class Episode(Base):
    __tablename__ = "episodes"
    __table_args__ = (UniqueConstraint("experiment_run_id", "case_index", "policy_key"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    experiment_run_id: Mapped[str] = mapped_column(ForeignKey("experiment_runs.id"), index=True)
    case_index: Mapped[int]
    policy_key: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(30), default="succeeded")
    business_outcome: Mapped[str] = mapped_column(String(30))
    result: Mapped[dict] = mapped_column(JSON)
    trajectory: Mapped[list] = mapped_column(JSON)
    created_at: Mapped[float] = mapped_column(default=now)
