from workbench.errors import DomainError
from workbench.issues.service import assert_acyclic
from workbench.project_workflows.schemas import Definition, NodeInput, StaticInput


def invalid(message, **details):
    raise DomainError("invalid_graph", message, details=details)


def indexed(items):
    result = {item.key: item for item in items}
    if len(result) != len(items):
        invalid("标识不能重复")
    return result


def validate_definition(definition: Definition):
    roles = indexed(definition.roles)
    sources = indexed(definition.sources)
    nodes = indexed(definition.nodes)
    graph = {key: node.depends_on for key, node in nodes.items()}
    for key, dependencies in graph.items():
        if set(dependencies) - nodes.keys() or len(dependencies) != len(set(dependencies)):
            invalid("步骤依赖不存在或重复", node_key=key)
    assert_acyclic(graph)
    for pair in definition.distinct_roles:
        if pair[0] == pair[1] or set(pair) - roles.keys():
            invalid("互斥职责需引用两个不同的已定义职责")

    def upstream(key):
        result = set()
        pending = list(graph[key])
        while pending:
            dependency = pending.pop()
            if dependency not in result:
                result.add(dependency)
                pending.extend(graph[dependency])
        return result

    for key, node in nodes.items():
        if node.kind == "agent" and (
            node.role_key not in roles or not node.instruction.strip() or not node.output_key
        ):
            invalid("智能体步骤需要职责、执行指令和输出名称", node_key=key)
        if node.kind != "agent" and (node.role_key or node.required_capability_ids):
            invalid("人工步骤无需绑定智能体或工具", node_key=key)
        if node.kind == "human_input":
            indexed(node.fields)
            if not node.fields or not node.output_key:
                invalid("人工输入必须包含字段和输出名称", node_key=key)
            for field in node.fields:
                if field.min is not None and field.max is not None and field.min > field.max:
                    invalid("数值字段下限不能超过上限", node_key=key)
        elif node.fields:
            invalid("只有人工输入步骤可以定义字段", node_key=key)
        if node.kind == "review":
            reviewed = node.inputs.get(node.review_input_key or "")
            if (
                node.output_key
                or not isinstance(reviewed, NodeInput)
                or not nodes.get(reviewed.node_key)
                or nodes[reviewed.node_key].kind != "agent"
            ):
                invalid("确认步骤须指定一个智能体的正式成果", node_key=key)
        elif node.final or node.review_input_key:
            invalid("只有确认步骤可以设为验收点", node_key=key)
        ancestors = upstream(key)
        for name, item in node.inputs.items():
            if isinstance(item, StaticInput):
                if item.source_key not in sources:
                    invalid("静态来源不存在", node_key=key, input_key=name)
                if sources[item.source_key].kind == "attachment" and node.kind != "agent":
                    invalid("附件须选在读取它的智能体任务中", node_key=key, input_key=name)
                continue
            if item.node_key not in ancestors or nodes[item.node_key].output_key != item.output_key:
                invalid("输入必须指向上游已声明的输出", node_key=key, input_key=name)
            if item.approved_by:
                gate = nodes.get(item.approved_by)
                candidate = gate.inputs.get(gate.review_input_key or "") if gate else None
                if (
                    item.approved_by not in ancestors
                    or not gate
                    or gate.kind != "review"
                    or not isinstance(candidate, NodeInput)
                    or candidate.node_key != item.node_key
                    or candidate.output_key != item.output_key
                ):
                    invalid("确认步骤必须是上游，且审查同一输出", node_key=key, input_key=name)
    finals = [node.key for node in nodes.values() if node.final]
    if len(finals) != 1 or upstream(finals[0]) != nodes.keys() - set(finals):
        invalid("需要一个最终确认点，并由它等待所有步骤")
    return nodes


BUILTIN_DEFINITION = Definition.model_validate(
    {
        "roles": [
            {"key": "author", "label": "提案"},
            {"key": "evidence", "label": "举证"},
            {"key": "reviewer", "label": "独立复核"},
        ],
        "distinct_roles": [["author", "reviewer"]],
        "nodes": [
            {
                "key": "draft",
                "kind": "agent",
                "title": "提出方案",
                "role_key": "author",
                "instruction": "依据项目背景提出方案、约束和候选选择。",
                "output_key": "proposal",
            },
            {
                "key": "evidence",
                "kind": "agent",
                "title": "核实依据",
                "role_key": "evidence",
                "instruction": "检验方案主张，保留证据不足与待实测项目。",
                "output_key": "evidence",
                "depends_on": ["draft"],
                "inputs": {"proposal": {"node_key": "draft", "output_key": "proposal"}},
            },
            {
                "key": "review",
                "kind": "agent",
                "title": "复核约束",
                "role_key": "reviewer",
                "instruction": "独立检查约束和失败条件。",
                "output_key": "objections",
                "depends_on": ["draft"],
                "inputs": {"proposal": {"node_key": "draft", "output_key": "proposal"}},
            },
            {
                "key": "revision",
                "kind": "agent",
                "title": "修订与综合",
                "role_key": "author",
                "instruction": "回应证据和异议，交付修订建议及未决事项。",
                "output_key": "report",
                "depends_on": ["evidence", "review"],
                "inputs": {
                    "evidence": {"node_key": "evidence", "output_key": "evidence"},
                    "review": {"node_key": "review", "output_key": "objections"},
                },
            },
            {
                "key": "accept",
                "kind": "review",
                "title": "最终验收",
                "depends_on": ["revision"],
                "inputs": {"candidate": {"node_key": "revision", "output_key": "report"}},
                "review_input_key": "candidate",
                "final": True,
            },
        ],
    }
)
