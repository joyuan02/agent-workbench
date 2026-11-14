from sqlalchemy import select

from workbench.errors import DomainError
from workbench.project_workflows.models import NodeRun


def reservation_for(db, conversation_id):
    return db.scalar(
        select(NodeRun).where(
            NodeRun.conversation_id == conversation_id, NodeRun.reservation_released_at.is_(None)
        )
    )


def assert_free(db, *conversation_ids):
    reserved = db.scalar(
        select(NodeRun)
        .where(
            NodeRun.conversation_id.in_(conversation_ids), NodeRun.reservation_released_at.is_(None)
        )
        .limit(1)
    )
    if reserved:
        raise DomainError(
            "task_busy",
            "任务正在由项目工作流管理，请在运行页操作",
            409,
            {"run_id": reserved.run_id, "node_key": reserved.node_key},
        )
