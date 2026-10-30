"""Freeze a fresh role snapshot when a new step starts, never mid-request."""

from copy import deepcopy

from sqlalchemy import select

from workbench.capabilities.authorization import frozen_authority
from workbench.conversations.inputs import actor_snapshot
from workbench.conversations.models import ConversationMember
from workbench.runtime.models import AgentRun


def refresh_step_actor(session, run, step, settings):
    if run.manifest.get("snapshot_version", 1) >= 2:
        return
    if not run.manifest.get("live_handoffs") or step.attempt_count or step.ordinal == 0:
        return
    member = session.get(ConversationMember, step.slot)
    if not member:
        return
    actor = session.scalar(
        select(AgentRun).where(AgentRun.issue_run_id == run.id, AgentRun.slot == step.slot)
    )
    snapshot = actor_snapshot(session, member, settings, run.manifest["execution_id"])
    snapshot["permissions"] = actor.snapshot["permissions"]
    snapshot["capability_authorization"] = deepcopy(frozen_authority(actor.snapshot))
    actor.snapshot, actor.agent_version_id = snapshot, snapshot["agent_version_id"]
