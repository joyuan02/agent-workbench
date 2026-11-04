from sqlalchemy import select

from workbench.assurance.models import NotebookRevision
from workbench.assurance.service import frozen_notebook
from workbench.conversations.registry import create_conversation
from workbench.conversations.schemas import ConversationCreate


def test_project_baseline_is_explicit_frozen_and_cannot_be_overwritten(client, database):
    import pytest

    from workbench.assurance.schemas import Notebook
    from workbench.assurance.shared_parameters import prepare
    from workbench.errors import Conflict
    from workbench.projects.models import Project

    with database.transaction() as db:
        project = Project(title="共享参数项目")
        db.add(project)
        db.flush()
        master = create_conversation(
            db, ConversationCreate(title="基准来源", project_id=project.id)
        )
        child = create_conversation(db, ConversationCreate(title="评审任务", project_id=project.id))
        other = create_conversation(db, ConversationCreate(title="其他项目任务"))
        params = [
            {"key": "sets", "label": "套数", "value": "9", "unit": "套"},
            {"key": "price", "label": "单价", "value": "75", "unit": "元/套"},
            {"key": "total", "label": "材料费", "unit": "元", "expression": "sets*price"},
        ]
        db.add(
            NotebookRevision(
                conversation_id=master.id,
                revision=1,
                data=Notebook(share_project_parameters=True, parameters=params).model_dump(),
            )
        )
        db.flush()
        first = frozen_notebook(db, child)
        assert first["calculation"]["parameters"][-1]["computed"] == "675"
        assert first["shared_sources"][0]["conversation_id"] == master.id
        assert frozen_notebook(db, other)["data"]["parameters"] == []
        changed = Notebook.model_validate(first["data"])
        changed.parameters[0].value = "11"
        with pytest.raises(Conflict, match="不能在本任务覆盖"):
            prepare(db, child, changed)
        db.add(
            NotebookRevision(
                conversation_id=master.id,
                revision=2,
                data=Notebook(
                    share_project_parameters=True,
                    parameters=[{**p, "value": "90"} if p["key"] == "price" else p for p in params],
                ).model_dump(),
            )
        )
        db.flush()
        second = frozen_notebook(db, child)
        assert second["calculation"]["parameters"][-1]["computed"] == "810"
        assert first["calculation"]["parameters"][-1]["computed"] == "675"
        assert (
            db.scalar(select(NotebookRevision).where(NotebookRevision.conversation_id == child.id))
            is None
        )
