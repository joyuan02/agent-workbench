"""Narrow delivery checks, not a claim that prose is factually correct."""

import re

from workbench.errors import DomainError

_ACK = re.compile(r"已(?:完成|交付|提交|移交)|交接已完成|职责.*履行完毕|等待后续|交付完毕|工具结果")
_META = re.compile(
    r"已(?:完成|交付|提交|确认|处理)|交接|调度|后续|本步骤|当前步骤|上述成果|正文中的|实际交接|职责|等待|无需.*触发|成果包含|交付成果总结|明确了\d|识别了\d|区分了互斥|未预设唯一|基于此探索结果"
)


def receipt_only(content: str, goal: str = "") -> bool:
    # Explicit acknowledgements and short factual answers remain legitimate tasks.
    if re.search(
        r"(?:只需|只要|仅需|仅|请)(?:回复|回答|返回).{0,20}(?:收到|确认|已完成|OK)", goal, re.I
    ):
        return False
    if re.search(r"\d\s*[+*/=−-]\s*\d", content):
        return False
    if not _ACK.search(content):
        return False
    if re.search(r"\|.+\||\x60{3}|^#{1,6} (?!.*(?:交付声明|交付成果总结)).+", content, re.M):
        return False
    clauses = [
        re.sub(r"^[\s#*\-\d.]+", "", item).strip(" *：:")
        for item in re.split(r"[。！？\n]+", content)
    ]
    meaningful = [item for item in clauses if item]
    return bool(meaningful) and all(_META.search(item) for item in meaningful)


def validate_body(content: str, goal: str = "") -> None:
    if not content.strip():
        raise DomainError("delivery_missing", "未收到正式正文，请补交成果")
    if receipt_only(content, goal):
        raise DomainError(
            "delivery_missing", "回复只有交付或交接回执，尚未提供正式成果；已有草稿保留，可补交"
        )


def quality_instructions() -> str:
    return (
        "交付规则：直接交付本步骤完整正文，不能用‘已完成/见上述’替代。若资料不足，明确列出缺项与不能下的结论，"
        "不得声称已经审查未收到的内容。给定事实、算术推导、推断和情境假设要区分；比例写明分子、分母、观察范围。"
        "推演中的数字是假设示例，不是观测或成功率证据；无人回复不等于无需求。"
        "保持上游策略的名称、对象与版本；修改时明确标为修订，并说明依据。综合者采纳的建议不等于各方确认的共识。"
        "格式服从用户要求，不强制章节或长文。实际传递与运行状态由平台记录，不要自述已通知或已触发他人。"
    )


def validate_requirements(content, requirements):
    missing = [item for item in requirements if item.casefold() not in content.casefold()]
    if missing:
        raise DomainError(
            "delivery_incomplete",
            "正文缺少已配置的交付关键词：" + "、".join(missing),
            details={"missing_keywords": missing},
        )
