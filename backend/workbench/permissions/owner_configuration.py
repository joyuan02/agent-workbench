"""Owner HTTP compatibility; capability grants never live in management policy."""

from pydantic import Field
from sqlalchemy.orm import Session

from workbench.capabilities.authorization import CAPABILITY_AUTHORITY, freeze_authority
from workbench.catalog.models import Agent
from workbench.catalog.schemas import AgentCreate, AgentPublish
from workbench.errors import Conflict, NotFound
from workbench.permissions.policy import save_policy, snapshot_policy
from workbench.permissions.schemas import PolicyConfig, PolicyUpdate


class OwnerAgentCreate(AgentCreate):
    # Accept cached clients' transport fields without performing old synchronization.
    sync_capabilities: bool = Field(
        default=False, exclude=True, json_schema_extra={"deprecated": True}
    )


class OwnerAgentPublish(AgentPublish):
    sync_capabilities: bool = Field(
        default=False, exclude=True, json_schema_extra={"deprecated": True}
    )
    expected_policy_revision: int | None = Field(
        default=None, ge=0, exclude=True, json_schema_extra={"deprecated": True}
    )


class OwnerPolicyConfig(PolicyConfig):
    capability_ids: list[str] | None = Field(
        default=None, max_length=100, exclude=True, json_schema_extra={"deprecated": True}
    )


class OwnerPolicyUpdate(PolicyUpdate):
    config: OwnerPolicyConfig
    sync_capabilities: bool = Field(
        default=False, exclude=True, json_schema_extra={"deprecated": True}
    )
    expected_agent_revision: int | None = Field(
        default=None, ge=1, exclude=True, json_schema_extra={"deprecated": True}
    )


def describe_policy(session: Session, agent_id: str) -> dict:
    agent = session.get(Agent, agent_id)
    if agent is None or agent.deleted_at is not None:
        raise NotFound("智能体")
    authority = freeze_authority(session, agent_id)
    return {
        "agent_id": agent_id,
        **snapshot_policy(session, agent_id),
        "capability_authority": CAPABILITY_AUTHORITY,
        # Read-only projections keep cached clients from crashing on missing fields.
        # They are derived from the agent, never a second grant or writable policy.
        "agent_revision": authority["revision"],
        "selected_capability_ids": authority["capability_ids"],
    }


def save_owner_policy(session: Session, agent_id: str, data: OwnerPolicyUpdate) -> dict:
    if data.sync_capabilities or "capability_ids" in data.config.model_fields_set:
        raise Conflict("功能权限已移到智能体配置，请刷新页面后在智能体页面设置功能")
    save_policy(session, agent_id, data)
    return describe_policy(session, agent_id)
