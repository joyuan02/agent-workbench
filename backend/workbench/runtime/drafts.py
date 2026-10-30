"""Cache public response bodies separately from tool receipts and private reasoning."""

import re

from sqlalchemy import select

from workbench.errors import DomainError
from workbench.runtime.delivery_checks import receipt_only, validate_body
from workbench.runtime.delivery_models import DeliveryDraft
from workbench.runtime.models import StepAttempt

PUBLISH = re.compile(r"^\s*\[\[publish_draft:([a-f0-9-]{36})\]\]\s*$")


def save_draft(session, store, attempt, content, *, partial=False):
    if not content or not content.strip() or PUBLISH.fullmatch(content):
        return None
    existing = session.scalar(select(DeliveryDraft).where(DeliveryDraft.attempt_id == attempt.id))
    if existing:
        return existing
    digest, key = store.write(content)
    draft = DeliveryDraft(
        step_id=attempt.step_id,
        attempt_id=attempt.id,
        content_hash=digest,
        storage_key=key,
        state="partial" if partial else "receipt" if receipt_only(content) else "ready",
    )
    session.add(draft)
    session.flush()
    return draft


def available_drafts(session, step_id):
    return list(
        session.scalars(
            select(DeliveryDraft)
            .join(StepAttempt, StepAttempt.id == DeliveryDraft.attempt_id)
            .where(DeliveryDraft.step_id == step_id, DeliveryDraft.state == "ready")
            .order_by(StepAttempt.number)
        )
    )


def delivery_body(session, store, step, content, goal):
    match = PUBLISH.fullmatch(content)
    if match:
        draft = session.get(DeliveryDraft, match[1])
        if not draft or draft.step_id != step.id or draft.state != "ready":
            raise DomainError("delivery_draft_invalid", "只能发布本步骤完整且未截断的草稿")
        body = store.read(draft)
        validate_body(body, goal)
        return body, {"source_draft_id": draft.id, "source_attempt_id": draft.attempt_id}
    validate_body(content, goal)
    return content, {}


def append_draft_guidance(session, step, request):
    drafts = available_drafts(session, step.id)
    if drafts:
        request["messages"][0]["content"] += (
            "\n已缓存本步骤公开正文草稿（不含思考内容）："
            + "; ".join(d.id for d in drafts)
            + "。若原样沿用其中一份完整正文，最终仅输出 [[publish_draft:草稿ID]]；若有修订则输出完整修订正文。不能只回复交接确认。"
        )
    if step.delivery_repairs:
        previous = session.scalar(
            select(StepAttempt)
            .where(StepAttempt.step_id == step.id, StepAttempt.status == "failed")
            .order_by(StepAttempt.number.desc())
            .limit(1)
        )
        request["messages"][0]["content"] += (
            "\n上次交付校验未通过："
            + ((previous.error or "正文或引用不完整") if previous else "正文或引用不完整")
            + "。本次请补交完整且引用有效的成果正文；若修正引用，应输出完整修订正文，不要原样发布无效引用草稿。"
        )
