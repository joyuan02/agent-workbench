import asyncio
import contextlib

from sqlalchemy import select

from workbench.common import now
from workbench.config import Settings
from workbench.conversations.handoffs import refresh_step_actor
from workbench.conversations.publication import gate_result, should_skip
from workbench.errors import BudgetExhausted, DomainError, LeaseLost
from workbench.permissions.operations import ApprovalRequired
from workbench.permissions.runner import prepare_request, store_tool_turn
from workbench.runtime.artifacts import ArtifactStore
from workbench.runtime.context import build_request
from workbench.runtime.delivery_checks import receipt_only
from workbench.runtime.delivery_publication import publish_delivery
from workbench.runtime.drafts import delivery_body, save_draft
from workbench.runtime.models import RunStep, StepAttempt
from workbench.runtime.providers import provider_for
from workbench.runtime.service import emit
from workbench.runtime.store import Lease, RuntimeStore


class IssueExecutor:
    def __init__(self, store: RuntimeStore, artifacts: ArtifactStore, settings: Settings):
        self.store = store
        self.artifacts = artifacts
        self.settings = settings

    async def execute(self, lease: Lease) -> None:
        heartbeat = asyncio.create_task(self._heartbeat(lease))
        active: dict[str, asyncio.Task] = {}
        errors: list[BaseException] = []
        failed_ids: set[str] = set()
        try:
            while True:
                if not active and self.store.boundary(lease):
                    return
                with self.store.database.transaction() as session:
                    run = self.store.guard(session, lease)
                    if any(h["status"] == "denied" for h in run.manifest.get("handoffs", [])):
                        raise DomainError(
                            "handoff_denied",
                            "交接目标已失效或授权已撤销，已有成果已保存，请补充要求后开始新一轮",
                        )
                    from workbench.conversations.delegation import activate_handoff

                    for completed in session.scalars(
                        select(RunStep).where(
                            RunStep.issue_run_id == run.id, RunStep.status == "succeeded"
                        )
                    ):
                        activate_handoff(session, run, completed, self.settings)
                    session.flush()
                    all_steps = list(
                        session.scalars(
                            select(RunStep)
                            .where(
                                RunStep.issue_run_id == lease.run_id,
                            )
                            .order_by(RunStep.ordinal, RunStep.key)
                        )
                    )
                    steps = [s for s in all_steps if s.status not in ("succeeded", "skipped")]
                    if not steps:
                        break
                    from workbench.framework.graph import dependencies
                    from workbench.runtime.execution_policy import PROTECTION_REASONS

                    by_key = {s.key: s for s in all_steps}
                    ready_ids = [
                        step.id
                        for step in steps
                        if step.id not in active
                        and step.id not in failed_ids
                        and step.status != "failed"
                        and all(
                            by_key[k].status in ("succeeded", "skipped")
                            for k in dependencies(run, step, all_steps)
                        )
                        and run.status == "running"
                        and not any(
                            isinstance(e, (ApprovalRequired, BudgetExhausted))
                            or isinstance(e, DomainError)
                            and e.code in PROTECTION_REASONS
                            for e in errors
                        )
                    ]
                    available = max(
                        0,
                        run.manifest.get("execution_limits", {}).get("max_active_steps", 12)
                        - len(active),
                    )
                    ready_ids = ready_ids[:available]
                    if not ready_ids and not active:
                        if errors:
                            from workbench.runtime.execution_policy import modern
                            from workbench.runtime.failures import failure_priority

                            failures = [
                                e
                                for e in errors
                                if not isinstance(e, (ApprovalRequired, BudgetExhausted))
                                and not (
                                    isinstance(e, DomainError) and e.code in PROTECTION_REASONS
                                )
                            ]
                            raise min(
                                (failures or errors) if modern(run) else errors,
                                key=failure_priority,
                            )
                        raise DomainError(
                            "step_failed"
                            if any(s.status == "failed" for s in steps)
                            else "plan_blocked",
                            "仍有失败或阻塞节点，已保留后续安排；请检查依赖或重试失败节点",
                        )
                for step_id in ready_ids:
                    active[step_id] = asyncio.create_task(self._execute_step(lease, step_id))
                completed, _ = await asyncio.wait(
                    active.values(), return_when=asyncio.FIRST_COMPLETED
                )
                for identity, task in list(active.items()):
                    if task not in completed:
                        continue
                    del active[identity]
                    try:
                        task.result()
                    except (LeaseLost, asyncio.CancelledError):
                        raise
                    except Exception as exc:
                        failed_ids.add(identity)
                        errors.append(exc)
            self.store.finish(
                lease,
                "succeeded",
                "steps_completed" if run.manifest.get("conversation") else "acceptance_met",
            )
        except ApprovalRequired:
            self.store.finish(
                lease, "paused", "approval_required", "平台变更等待确认，可在本次对话或设置中处理"
            )
        except LeaseLost:
            return
        except BudgetExhausted:
            from workbench.runtime.execution_policy import modern

            with self.store.database.transaction() as session:
                status = "paused" if modern(self.store.guard(session, lease)) else "partial"
            self.store.finish(
                lease, status, "budget_exhausted", "已达到本轮模型请求限制，进度已保存；可继续执行"
            )
        except DomainError as exc:
            from workbench.runtime.execution_policy import PROTECTION_REASONS, modern

            with self.store.database.transaction() as session:
                pause = modern(self.store.guard(session, lease)) and exc.code in PROTECTION_REASONS
            self.store.finish(lease, "paused" if pause else "failed", exc.code, exc.message)
        except asyncio.CancelledError:
            # On shutdown leave the lease to expire; recovery records ambiguous attempts.
            raise
        except Exception:
            self.store.finish(lease, "failed", "internal_error", "执行发生内部错误，请查看服务日志")
            raise
        finally:
            for task in active.values():
                task.cancel()
            await asyncio.gather(*active.values(), return_exceptions=True)
            heartbeat.cancel()
            with contextlib.suppress(asyncio.CancelledError, LeaseLost):
                await heartbeat

    async def _heartbeat(self, lease: Lease) -> None:
        while True:
            await asyncio.sleep(max(2, self.settings.lease_seconds / 4))
            self.store.heartbeat(lease)

    async def _execute_step(self, lease: Lease, step_id: str) -> None:
        retry = 0
        while True:
            with self.store.database.transaction() as session:
                run = self.store.guard(session, lease)
                if run.status != "running":
                    return
                step = session.get(RunStep, step_id)
                if run.manifest.get("project_workflow_run_id"):
                    from workbench.project_workflows.execution import checked_actor

                    definition = next(
                        item for item in run.manifest["steps"] if item["key"] == step.key
                    )
                    checked_actor(
                        session,
                        run.manifest["participants"][0],
                        definition.get("required_capability_ids", []),
                    )
                if should_skip(session, run, step):
                    step.status = "skipped"
                    emit(session, run.workflow_run_id, run.id, "step_skipped", step=step.key)
                    return
                refresh_step_actor(session, run, step, self.settings)
                request = build_request(session, self.artifacts, run, step)
                from workbench.channels.legacy import resolve_legacy_request
                from workbench.runtime.context_budget import enforce_budget, select_context

                request = select_context(resolve_legacy_request(request))
                request = prepare_request(session, run, step, request, self.artifacts)
                from workbench.runtime.paused_results import ready_result

                paused = ready_result(session, step, request)
                from workbench.assurance.runtime import ready_submission
                from workbench.runtime.results import ModelResult

                submitted = ready_submission(session, step, request)
                if submitted:
                    submission_id, body, _quality = submitted
                    prior = session.get(StepAttempt, submission_id)
                    submission_result = ModelResult(body, prior.usage, "work_submission")
                if not submitted:
                    request = enforce_budget(request)
            if submitted:
                try:
                    self._publish(
                        lease,
                        step_id,
                        submission_id,
                        request,
                        submission_result,
                        tool_delivery=True,
                    )
                    return
                except DomainError as exc:
                    if exc.code not in ("delivery_missing", "delivery_incomplete"):
                        raise
                    with self.database.transaction() as session:
                        from workbench.assurance.models import WorkRecord

                        self._guard_running(session, lease)
                        step = session.get(RunStep, step_id)
                        if step.delivery_repairs >= 1:
                            raise
                        step.delivery_repairs += 1
                        record = session.get(WorkRecord, step_id)
                        record.data = {
                            **record.data,
                            "state": "planned",
                            "last_feedback": {
                                "code": exc.code,
                                "message": exc.message,
                                "details": exc.details,
                            },
                        }
                    continue
            if paused:
                previous_id, frozen_request, completed = paused
                self._publish(lease, step_id, previous_id, frozen_request, completed)
                return
            if request.get("work_needs_input"):
                raise DomainError(
                    "work_no_progress",
                    "相同工作检查已连续三次未通过，草稿已保留；请补充资料或要求后重新分析："
                    + request["work_needs_input"],
                )
            if request.get("approval_pending"):
                raise ApprovalRequired()
            if request.get("capability_pending"):
                from workbench.capabilities.execution import execute_pending

                await execute_pending(
                    self.store,
                    lease,
                    request["capability_pending"],
                    self.artifacts,
                    settings=self.settings,
                )
                continue
            attempt_id = self.store.reserve_attempt(lease, step_id, request)
            if attempt_id is None:
                return
            result = None
            try:
                provider = provider_for(self.settings, request["model_spec"], self.store.database)
                from workbench.runtime.streaming import complete_observed

                observed_request = {
                    **request,
                    "_execution": {
                        "run_id": lease.run_id,
                        "step_id": step_id,
                        "attempt_id": attempt_id,
                    },
                }
                result = await complete_observed(
                    provider, observed_request, self.store, lease, attempt_id
                )
                if result.tool_calls:
                    store_tool_turn(self.store, lease, step_id, attempt_id, result, self.artifacts)
                    # A complete body plus a pure authorized handoff is already a delivery.
                    # No acknowledgement round is needed and tool history remains intact.
                    if (
                        result.content.strip()
                        and not receipt_only(result.content)
                        and all(c["name"] == "workbench_delegate_task" for c in result.tool_calls)
                    ):
                        with self.store.database.transaction() as session:
                            run = self.store.guard(session, lease)
                            step = session.get(RunStep, step_id)
                            replay = prepare_request(
                                session,
                                run,
                                step,
                                build_request(session, self.artifacts, run, step),
                            )
                            accepted = replay.get("tool_receipts", [])
                            ready = accepted and all(
                                r["result"].get("status") in ("scheduled", "queued")
                                for r in accepted
                            )
                        if ready:
                            self._publish(
                                lease, step_id, attempt_id, request, result, tool_delivery=True
                            )
                            return
                    retry = 0
                    continue
                if request["phase"] == "gate":
                    gate_result(result.content)
                self._publish(lease, step_id, attempt_id, request, result)
                return
            except DomainError as exc:
                self.store.fail_attempt(
                    lease,
                    attempt_id,
                    exc.message,
                    {
                        **exc.details,
                        "code": exc.code,
                        **(
                            {"partial_response": result.content}
                            if result and exc.code in ("delivery_missing", "delivery_incomplete")
                            else {}
                        ),
                    },
                )
                if exc.code == "execution_interrupted":
                    with self.store.database.transaction() as session:
                        run = self.store.guard(session, lease)
                        session.get(RunStep, step_id).status = "pending"
                        session.get(StepAttempt, attempt_id).status = "interrupted"
                        if run.status == "running":
                            run.status = "pause_requested"
                    raise
                if exc.details.get("partial_response") and exc.code not in (
                    "delivery_missing",
                    "delivery_incomplete",
                ):
                    with self.store.database.transaction() as session:
                        self.store.guard(session, lease)
                        save_draft(
                            session,
                            self.artifacts,
                            session.get(StepAttempt, attempt_id),
                            exc.details["partial_response"],
                            partial=True,
                        )
                if exc.code in ("delivery_missing", "delivery_incomplete"):
                    with self.store.database.transaction() as session:
                        run = self.store.guard(session, lease)
                        step = session.get(RunStep, step_id)
                        attempt = session.get(StepAttempt, attempt_id)
                        save_draft(
                            session, self.artifacts, attempt, result.content if result else ""
                        )
                        repair = step.delivery_repairs < 1
                        if repair:
                            step.delivery_repairs += 1
                            step.status = "pending"
                    if repair:
                        continue
                from workbench.runtime.execution_policy import modern

                if (
                    retry >= 2
                    and exc.details.get("retry_safe")
                    and not exc.details.get("meaningful_output")
                ):
                    with self.store.database.transaction() as session:
                        current = self.store.guard(session, lease)
                        if modern(current):
                            raise DomainError(
                                "repeated_provider_failures",
                                "连续三次请求失败，已暂停；请检查模型连接后继续执行",
                            ) from exc
                if (
                    retry >= 2
                    or not exc.details.get("retry_safe")
                    or exc.details.get("meaningful_output")
                ):
                    raise
                retry += 1
                from workbench.channels.retry import backoff

                delay = backoff(retry, exc.details)
                if delay > 60:
                    raise
                await asyncio.sleep(delay)

    def _publish(self, lease, step_id, attempt_id, request, result, *, tool_delivery=False):
        with self.store.database.transaction() as session:
            run = self.store.guard(session, lease)
            from workbench.runtime.control import observe, require_running

            require_running(observe(self.store, lease, session))
            step = session.get(RunStep, step_id)
            attempt = session.get(StepAttempt, attempt_id)
            content = result.content
            if receipt_only(content, request.get("goal", "")):
                from workbench.runtime.tool_evidence import evidence_body

                content = evidence_body(session, step, content) or content
            body, provenance = (
                delivery_body(session, self.artifacts, step, content, request.get("goal", ""))
                if step.phase != "gate"
                else (content, {})
            )
            save_draft(session, self.artifacts, attempt, result.content)
            attempt.status = "tool_calls" if tool_delivery else "succeeded"
            attempt.response, attempt.usage, attempt.finished_at = (
                result.content,
                result.usage,
                now(),
            )
            if not tool_delivery:
                attempt.tool_response = {"diagnostics": result.diagnostics}
            step.status = "succeeded"
            from workbench.resources.files import collected_files, command_evidence

            files = {f["path"]: f for f in collected_files(session, self.artifacts, step.id)}
            files.update({f["path"]: f for f in result.diagnostics.get("files", [])})
            evidence = command_evidence(session, self.artifacts, step.id)
            from workbench.attachments.context import citation_receipts
            from workbench.attachments.store import BlobStore

            attachment_evidence = {}
            citations = (
                citation_receipts(
                    body, request, session, BlobStore.from_artifacts(self.artifacts.root)
                )
                if request.get("frozen_attachment_refs")
                or "#attachment/" in body
                or "attachment:" in body
                else []
            )
            if request.get("frozen_attachment_refs"):
                attachment_evidence = {
                    "attachment_citations": citations,
                    "attachment_context": {
                        "manifest": request.get("context_manifest"),
                        "image_inputs": result.diagnostics.get("media_inputs", []),
                        "input_submission": result.diagnostics.get("request_sent"),
                        "confirmed_submission": result.diagnostics.get("input_submitted"),
                        "semantic_reading": "not_verified",
                    },
                }
            publish_delivery(
                session,
                self.artifacts,
                run,
                step,
                body,
                provider=result.provider,
                input_ids=request["input_ids"],
                provenance={
                    "source_attempt_id": attempt.id,
                    "publication_attempt_id": attempt.id,
                    "files": list(files.values()),
                    "workspace_commands": evidence,
                    **attachment_evidence,
                    "execution_evidence": {
                        k: result.diagnostics[k]
                        for k in (
                            "workspace_hash",
                            "profile_hash",
                            "commands",
                            "verification",
                            "token_limit_enforced",
                            "internal_model_calls",
                        )
                        if k in result.diagnostics
                    },
                    **provenance,
                },
            )
            if run.status == "running":
                from workbench.conversations.delegation import activate_handoff

                activate_handoff(session, run, step, self.settings)
