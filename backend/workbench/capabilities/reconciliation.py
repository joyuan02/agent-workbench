"""Owner-triggered, provider-backed outcome checks; no invented success receipts."""

import asyncio
import json

from workbench.capabilities.models import CapabilityOperation
from workbench.capabilities.registry import capabilities
from workbench.common import fingerprint, now
from workbench.conversations.models import Conversation
from workbench.errors import Conflict, DomainError, NotFound
from workbench.issues.identity import assert_available
from workbench.permissions.policy import write_audit
from workbench.resources.invocations import InvocationServices
from workbench.runtime.models import IssueRun


async def reconcile(database, artifacts, settings, identity):
    with database.transaction() as session:
        operation = session.get(CapabilityOperation, identity)
        if not operation:
            raise NotFound("功能操作")
        if operation.status != "unknown":
            raise Conflict("仅结果未知的操作需要核对")
        run = session.get(IssueRun, operation.issue_run_id)
        if run.conversation_id:
            assert_available(session, session.get(Conversation, run.conversation_id))
        provider = capabilities.get(operation.capability_id, operation.snapshot["version"])
        if provider.reconcile is None:
            raise DomainError(
                "reconciliation_unsupported",
                "此功能没有可验证的远端回执接口；请保留未知记录并人工核对",
            )
        token = fingerprint([operation.status, operation.result])
        context = {"operation_id": identity, "run_id": run.id, "step_id": operation.step_id}
        context["services"] = InvocationServices(database, artifacts, settings, context)
        arguments = provider.arguments.model_validate(operation.arguments)
    result = await asyncio.wait_for(provider.reconcile(arguments, context), 30)
    if result.get("status") not in ("succeeded", "failed", "cancelled"):
        return {
            "status": "unknown",
            "message": "远端尚未给出明确终态，原记录保留",
            "observed_status": result.get("status"),
        }
    digest, key = artifacts.write(json.dumps(result, ensure_ascii=False))
    with database.transaction() as session:
        from workbench.issues.service import lock_graph

        lock_graph(session)
        operation = session.get(CapabilityOperation, identity)
        if fingerprint([operation.status, operation.result]) != token:
            raise Conflict("操作回执已变化，请刷新")
        operation.status = "applied"
        operation.result = {
            **result,
            "operation_status": "applied",
            "reconciled": True,
            "observed_at": now(),
        }
        operation.content_hash, operation.storage_key = digest, key
        operation.finished_at = now()
        write_audit(
            session,
            "capabilities.reconcile",
            "通过远端真实回执核对未知操作",
            {"operation_id": identity, "remote_status": result["status"]},
        )
        return operation.result
