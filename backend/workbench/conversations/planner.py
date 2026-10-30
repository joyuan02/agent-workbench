"""Small, deterministic routing grammar. Only user input reaches this compiler.

The model never chooses recipients. Unrecognized orchestration is rejected rather
than silently starting a different workflow. Each occurrence is a distinct step.
"""

import re

from workbench.conversations.mentions import command_text
from workbench.errors import DomainError
from workbench.policies import MAX_STEPS

SERIAL = re.compile(
    r"完成后|结束后|之后|然后|最后|接着|再(?:由|让|交给)?|随后|交给|→|->|依次|后[，, ]*$"
)
PARALLEL = re.compile(r"同时|并行|分别|一起|以及|和|与|、|及|[+＋&]")


def compile_plan(content: str, members: list[dict], recipient_ids: list[str]) -> dict:
    by_id = {m["id"]: m for m in members}
    for member_id in recipient_ids:
        if member_id not in by_id:
            raise DomainError("recipient", "收件人不在当前成员列表中")
    # Quoted material and fenced examples cannot schedule work.
    command = command_text(content)
    aliases: dict[str, list[dict]] = {}
    for member in members:
        for name in {
            member["alias"],
            member.get("agent_name", member["alias"]),
            *member.get("routing_aliases", []),
        }:
            aliases.setdefault(name, []).append(member)
    spellings: dict[str, dict[str, dict]] = {}
    for name, candidates in aliases.items():
        for spelling in ("@" + name, name if name.endswith("智能体") else name + "智能体"):
            for candidate in candidates:
                spellings.setdefault(spelling, {})[candidate["id"]] = candidate
    terms = [
        re.escape(name) + (r"(?![A-Za-z0-9_-])" if name.startswith("@") else "")
        for name in sorted(spellings, key=len, reverse=True)
    ]
    pattern = re.compile("|".join(terms)) if terms else None
    matches = list(pattern.finditer(command)) if pattern else []
    # An explicit unknown @ must not turn into an invocation of the default role.
    covered = {m.start() for m in matches if m.group().startswith("@")}
    for at in re.finditer(r"@[^\s@，,。；;：:]+", command):
        if at.start() not in covered:
            raise DomainError(
                "unknown_mention", f"无法识别 {at.group()}，请从 @ 候选中选择智能体，或使用完整名称"
            )
    if re.search(
        r"直到.*(?:成功|通过|满意)|无限(?:循环|执行|重试)|一直(?:讨论|执行|循环)|反复(?:讨论|执行|重试)",
        command,
    ):
        raise DomainError(
            "unbounded_plan", "请把循环写成明确的有限步骤，例如 @A 草案，然后 @B 评审，最后 @A 修订"
        )
    if len(matches) > 1 and "否则" in command:
        raise DomainError(
            "unsupported_branch", "请把‘否则’分支拆成独立消息；当前支持条件成立时接力"
        )
    if not matches:
        selected = list(dict.fromkeys(recipient_ids)) or (
            [members[0]["id"]] if len(members) == 1 else []
        )
        if not selected:
            raise DomainError("recipient_required", "请选择回复的智能体，或在任务描述中 @成员")
        return {
            "steps": [
                {
                    "key": f"reply-{i + 1}",
                    "member_id": mid,
                    "name": by_id[mid]["alias"],
                    "ordinal": 0,
                    "input_step_keys": [],
                    "instruction": content,
                }
                for i, mid in enumerate(selected)
            ],
            "parser": "explicit-recipients",
        }
    if len(matches) > MAX_STEPS:
        raise DomainError("plan_limit", "一次最多安排 12 个步骤，请拆开发送")
    steps: list[dict] = []
    frontier: list[str] = []
    stage = 0
    dependencies: list[str] = []
    for i, match in enumerate(matches):
        candidates = list(spellings[match.group()].values())
        if len(candidates) != 1:
            raise DomainError(
                "ambiguous_mention", f"「{match.group()}」对应多个成员，请使用唯一别名"
            )
        if i:
            connector = command[matches[i - 1].end() : match.start()]
            if SERIAL.search(connector):
                dependencies = list(frontier)
                stage += 1
                frontier = []
            elif not PARALLEL.search(connector):
                raise DomainError(
                    "ambiguous_order",
                    "多个 @ 之间请写明‘然后’或‘并行’，也可以直接选择多个收件人并行回复",
                )
        segment = command[
            match.end() : matches[i + 1].start() if i + 1 < len(matches) else len(command)
        ].strip(" ，,。；;\n")
        step = {
            "key": f"reply-{i + 1}",
            "member_id": candidates[0]["id"],
            "name": candidates[0]["alias"],
            "ordinal": stage,
            "input_step_keys": list(dependencies),
            "instruction": segment or content,
        }
        # Conditions may only gate an explicitly named, authorized successor.
        if i and re.search(r"如果|若|如有|发现问题|存在问题", connector):
            condition = connector.strip()
            gate = {
                "key": f"gate-{i + 1}",
                "member_id": steps[-1]["member_id"],
                "name": steps[-1]["name"],
                "ordinal": stage,
                "input_step_keys": list(dependencies),
                "instruction": condition,
                "gate": True,
            }
            steps.append(gate)
            step["ordinal"] = stage + 1
            step["input_step_keys"] = [*dependencies, gate["key"]]
            step["gate_key"] = gate["key"]
            stage += 1
        steps.append(step)
        frontier.append(step["key"])
    return {"steps": steps, "parser": "mentions-v1"}
