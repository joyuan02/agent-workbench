from sqlalchemy import select

from workbench.catalog.models import Agent
from workbench.catalog.schemas import AgentConfig, AgentCreate, SkillCreate
from workbench.catalog.service import create_agent, create_skill
from workbench.db import Database
from workbench.issues.service import lock_graph
from workbench.issues.templates import create_debate


def seed_workspace(database: Database) -> None:
    with database.transaction() as session:
        lock_graph(session)
        if session.scalar(select(Agent.id).limit(1)):
            return
        skill = create_skill(
            session,
            SkillCreate(
                name="证据与假设分离",
                description="将主张、依据、适用条件和待验证项分开。",
                content="# 证据与假设分离\n\n每条重要主张标出依据与来源；没有证据时明确说不足。"
                "区分已获取资料、推断与假设。不要虚构搜索、引用或检验结果。",
            ),
        )
        specs = [
            (
                "策略生成专家",
                "提出可执行方案",
                "负责生成候选方案，说明目标、条件、取舍和验证方法。",
            ),
            ("证据研究专家", "核实支持与限制", "核实主张与材料的支持关系；允许结论为证据不足。"),
            (
                "反驳专家",
                "找实质漏洞与失败条件",
                "审查前提、反例、成本和约束遗漏；允许判定无实质问题。",
            ),
            (
                "综合评议专家",
                "整合依据与分歧",
                "逐项回应问题，保留不确定性，给出条件化结论，不强求一致。",
            ),
        ]
        agents = [
            create_agent(
                session,
                AgentCreate(
                    name=name,
                    description=description,
                    config=AgentConfig(
                        instructions=instructions,
                        sop=["确认输入与约束", "提出有依据的判断", "交付成果与未决项"],
                        skill_version_ids=[skill["id"]],
                    ),
                ),
            )
            for name, description, instructions in specs
        ]
        create_debate(
            session,
            "探索一个更可靠的策略方案",
            "形成一份可执行策略，明确依据、风险和验证方法。",
            "这是预置的协作流程示例。请替换为你的真实任务背景；演示角色不会调用真实模型。",
            [agent["version_id"] for agent in agents],
        )
