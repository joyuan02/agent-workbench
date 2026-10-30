"""Resource checks owned by providers, rather than role names in the scheduler."""


def diagnosis(inputs, agent_id):
    return None if inputs.get("cases") else "请在本次私聊关联目标任务诊断授权"


def search(inputs, agent_id):
    policy = inputs.get("research", {})
    return (
        None
        if policy.get("mode") == "search" and not policy.get("historical")
        else "本次任务未开放实时搜索"
    )


def web(inputs, agent_id):
    policy = inputs.get("research", {})
    return (
        None
        if policy.get("mode", "off") != "off" and not policy.get("historical")
        else "本次任务未开放网页读取"
    )


def workspace(inputs, agent_id):
    return None if inputs.get("environment_connection") else "请为本次任务配置隔离执行环境"


def scenario(inputs, agent_id):
    policy = inputs.get("scenario") or {}
    return None if agent_id in policy.get("bindings", {}) else "本智能体尚未分配场景位置"
