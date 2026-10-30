from sqlalchemy.orm import Session

from workbench.issues.schemas import IssueConfig, IssueCreate, Participant
from workbench.issues.service import create_issue


def create_debate(
    session: Session, title: str, goal: str, background: str, agent_version_ids: list[str]
) -> dict:
    parent = create_issue(
        session, IssueCreate(title=title, config=IssueConfig(goal=goal, background=background))
    )
    specs = [
        ("列举可能性", "列举候选方案、关键假设和评价尺度。", agent_version_ids[0], []),
        ("支持证据", "核实候选方案的支持依据、适用条件和证据不足项。", agent_version_ids[1], [0]),
        ("独立反驳", "审查候选方案的失败条件、反例和约束遗漏。", agent_version_ids[2], [0]),
        (
            "综合评议",
            "综合指定成果，回应质疑，给出条件化决策与未解决问题。",
            agent_version_ids[3],
            [0, 1, 2],
        ),
    ]
    children = []
    for label, task, version, sources in specs:
        children.append(
            create_issue(
                session,
                IssueCreate(
                    title=f"{label} · {title}",
                    parent_id=parent["id"],
                    dependency_ids=[children[index]["id"] for index in sources],
                    config=IssueConfig(
                        goal=task,
                        participants=[
                            Participant(
                                slot="expert", agent_version_id=version, responsibility=task
                            )
                        ],
                    ),
                ),
            )
        )
    return {"parent": parent, "issues": children, "target_issue_id": children[-1]["id"]}
