from dataclasses import asdict, dataclass

from workbench.errors import DomainError


@dataclass(frozen=True)
class StepSpec:
    key: str
    ordinal: int
    slot: str
    phase: str
    input_step_keys: tuple[str, ...] = ()
    is_final: bool = False

    def to_dict(self) -> dict:
        data = asdict(self)
        data["input_step_keys"] = list(self.input_step_keys)
        return data


def compile_steps(config: dict) -> list[StepSpec]:
    members = config["participants"]
    mode = config["mode"]
    if mode == "single":
        if len(members) != 1:
            raise DomainError("participants", "单角色执行必须选择一名参与者")
        return [StepSpec("execute", 0, members[0]["slot"], "execute", is_final=True)]
    if mode == "review":
        if len(members) != 2:
            raise DomainError("participants", "生成与评审必须选择两名参与者")
        author, reviewer = members[0]["slot"], members[1]["slot"]
        steps = [StepSpec("draft", 0, author, "draft")]
        previous = "draft"
        for round_number in range(1, config["rounds"] + 1):
            critique = f"review-{round_number}"
            revision = f"revise-{round_number}"
            steps.append(StepSpec(critique, len(steps), reviewer, "review", (previous,)))
            steps.append(
                StepSpec(
                    revision,
                    len(steps),
                    author,
                    "revise",
                    (previous, critique),
                    is_final=round_number == config["rounds"],
                )
            )
            previous = revision
        return steps
    if len(members) < 3:
        raise DomainError("participants", "独立分析后综合至少需要两名分析者和一名综合者")
    independent = [
        StepSpec(f"independent-{i}", 0, member["slot"], "independent")
        for i, member in enumerate(members[:-1])
    ]
    return [
        *independent,
        StepSpec(
            "synthesis",
            1,
            members[-1]["slot"],
            "synthesis",
            tuple(step.key for step in independent),
            is_final=True,
        ),
    ]
