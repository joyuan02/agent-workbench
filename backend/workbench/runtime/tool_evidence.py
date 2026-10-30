"""A real persisted tool outcome can be a concise deliverable; prose alone cannot."""

import json

from sqlalchemy import select

from workbench.permissions.models import ToolOperation
from workbench.runtime.drafts import available_drafts


def evidence_body(session, step, receipt):
    if available_drafts(session, step.id):
        return None
    operations = list(
        session.scalars(
            select(ToolOperation)
            .where(ToolOperation.step_id == step.id, ToolOperation.status != "pending")
            .order_by(ToolOperation.created_at)
        )
    )
    if not operations:
        return None
    lines = []
    labels = {"applied": "已执行", "denied": "未获授权", "failed": "操作失败", "rejected": "已拒绝"}
    for operation in operations:
        lines.append(
            f"**{operation.tool_name} · {labels.get(operation.status, operation.status)}**"
        )
        result = json.dumps(operation.result, ensure_ascii=False, indent=2)
        lines.append(
            "\x60\x60\x60json\n"
            + (result if len(result) <= 12000 else result[:12000] + "\n…完整结果见平台操作记录")
            + "\n\x60\x60\x60"
        )
    return "\n\n".join(lines)
