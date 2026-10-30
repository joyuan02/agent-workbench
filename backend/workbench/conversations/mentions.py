"""Stable @ references use UTF-16 offsets, matching browser selection positions."""

import re

from workbench.common import fingerprint
from workbench.errors import DomainError


def validate_mentions(content: str, mentions: list[dict]) -> None:
    encoded = content.encode("utf-16-le")
    previous = 0
    for item in sorted(mentions, key=lambda m: m["start"]):
        start, end = item["start"], item["end"]
        try:
            text = encoded[start * 2 : end * 2].decode("utf-16-le")
        except UnicodeDecodeError:
            raise DomainError("mention_range", "智能体引用的位置无效，请重新选择") from None
        if (
            start < previous
            or end <= start
            or end * 2 > len(encoded)
            or text != item["text"]
            or not text.startswith("@")
        ):
            raise DomainError("mention_range", "智能体引用已变化，请重新选择")
        previous = end


def command_text(content: str) -> str:
    # Preserve offsets so excluded references cannot later become dispatch tokens.
    def mask(match):
        return "".join("\n" if c == "\n" else " " for c in match.group())

    text = re.sub(r"```[\s\S]*?(?:```|$)|~~~[\s\S]*?(?:~~~|$)", mask, content)
    text = re.sub(r"(?m)^\s*>[^\n]*", mask, text)
    text = re.sub(r'`[^`]*`|“[^”]*”|「[^」]*」|"[^"\n]*"', mask, text)
    text = re.sub(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|\\@[^\s，,。；;]*", mask, text)
    # Naming a role as reference material is not an execution request.
    text = re.sub(r"(?:参考|引用|提到|提及|关于|感谢|谢谢)\s*@[\w\u4e00-\u9fff-]+", mask, text)
    return text


def bind_mentions(
    content: str, mentions: list[dict], candidates: list[dict]
) -> tuple[str, list[dict]]:
    validate_mentions(content, mentions)
    by_agent = {}
    for candidate in candidates:
        by_agent.setdefault(candidate["agent_id"], []).append(candidate)
    encoded = content.encode("utf-16-le")
    replacements = []
    for mention in mentions:
        options = by_agent.get(mention["agent_id"], [])
        if not options:
            raise DomainError("mention_missing", "引用的智能体已删除或不可用")
        exact = [m for m in options if "@" + m["alias"] == mention["text"]]
        if len(exact) == 1:
            target = exact[0]
        elif len(options) == 1:
            target = options[0]
        else:
            raise DomainError("ambiguous_mention", "此智能体有多个会话成员，请使用唯一成员别名")
        token = (
            "@__bound_"
            + fingerprint(
                {"content": content, "agent": mention["agent_id"], "start": mention["start"]}
            )[:24]
            + "__"
        )
        target.setdefault("routing_aliases", []).append(token[1:])
        replacements.append((mention["start"], mention["end"], token))
    for start, end, token in sorted(replacements, reverse=True):
        encoded = encoded[: start * 2] + token.encode("utf-16-le") + encoded[end * 2 :]
    return encoded.decode("utf-16-le"), candidates
