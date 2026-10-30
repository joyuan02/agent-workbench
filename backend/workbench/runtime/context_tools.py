"""Read only the exact sources frozen for this request, never global task history."""

from types import SimpleNamespace

NAME = "workbench_read_context"


def definition():
    return {
        "name": NAME,
        "description": "按需读取本次清单的冻结附件、Skill参考或历史原文。附件用next_cursor续读，可按已授权页/slide/sheet/range/成员缩小范围；返回结构与定位。只读资料，不执行脚本。",
        "parameters": {
            "type": "object",
            "properties": {
                "source_id": {"type": "string"},
                "start": {"type": "integer", "minimum": 0},
                "length": {"type": "integer", "minimum": 1, "maximum": 16000},
                "cursor": {"type": "string", "maxLength": 4096},
                "selector": {
                    "type": "object",
                    "properties": {
                        "segment_ids": {"type": "array", "items": {"type": "string"}},
                        "pages": {"type": "array", "items": {"type": "integer", "minimum": 1}},
                        "slides": {"type": "array", "items": {"type": "integer", "minimum": 1}},
                        "sheet": {"type": "string"},
                        "cell_range": {"type": "string"},
                        "zip_members": {"type": "array", "items": {"type": "string"}},
                    },
                    "additionalProperties": False,
                },
            },
            "required": ["source_id"],
            "additionalProperties": False,
        },
    }


def perform(request, call, session=None, store=None):
    args = call.get("arguments", {})
    if set(args) - {"source_id", "start", "length", "cursor", "selector"}:
        return SimpleNamespace(
            status="rejected", result={"status": "rejected", "message": "参数不受支持"}
        )
    source = request.get("context_sources", {}).get(args.get("source_id"))
    start, length = args.get("start", 0), args.get("length", 16000)
    if (
        not source
        or type(start) is not int
        or type(length) is not int
        or start < 0
        or not 1 <= length <= 16000
    ):
        return SimpleNamespace(
            status="rejected",
            result={"status": "rejected", "message": "来源不在本次授权清单或范围无效"},
        )
    if source.get("kind") == "attachment":
        from workbench.attachments.context import read_source
        from workbench.errors import DomainError

        try:
            return SimpleNamespace(
                status="applied", result=read_source(session, store, source, args)
            )
        except DomainError as exc:
            return SimpleNamespace(
                status="rejected",
                result={"status": "rejected", "code": exc.code, "message": exc.message},
            )
    if args.get("cursor") is not None or args.get("selector") is not None:
        return SimpleNamespace(
            status="rejected",
            result={"status": "rejected", "message": "该来源不支持附件范围或游标"},
        )
    if source.get("web_source_id"):
        from workbench.errors import DomainError
        from workbench.resources.evidence import read_web_source

        try:
            text = read_web_source(session, store, source, request)
        except DomainError as exc:
            return SimpleNamespace(
                status="rejected",
                result={"status": "rejected", "code": exc.code, "message": exc.message},
            )
    elif source.get("file_id"):
        if session is None:
            return SimpleNamespace(
                status="rejected", result={"status": "rejected", "message": "文件读取服务不可用"}
            )
        from workbench.skills.packages import decode_text
        from workbench.skills.service import get_file

        file = get_file(session, source["version_id"], source["file_id"])
        import hashlib

        if (
            file.content_hash != source["hash"]
            or hashlib.sha256(file.data).hexdigest() != source["hash"]
        ):
            return SimpleNamespace(
                status="rejected", result={"status": "rejected", "message": "冻结文件校验失败"}
            )
        text = decode_text(file.data)
        if text is None:
            return SimpleNamespace(
                status="rejected", result={"status": "rejected", "message": "文件不是文本"}
            )
    elif source.get("message_id"):
        from workbench.common import fingerprint
        from workbench.conversations.models import Message

        message = session.get(Message, source["message_id"]) if session else None
        from workbench.resources.scopes import message_visible

        if (
            not message
            or message.conversation_id != source["conversation_id"]
            or fingerprint(message.content) != source["hash"]
            or not message_visible(
                session,
                message,
                request.get("conversation_id", source["conversation_id"]),
                set(request.get("case_ids", [])),
            )
        ):
            return SimpleNamespace(
                status="rejected", result={"status": "rejected", "message": "冻结消息校验失败"}
            )
        text = message.content
    elif source.get("operation_id"):
        from workbench.capabilities.models import CapabilityOperation
        from workbench.runtime.artifacts import ArtifactStore

        operation = session.get(CapabilityOperation, source["operation_id"]) if session else None
        if (
            not operation
            or operation.issue_run_id != source["run_id"]
            or operation.step_id != source["step_id"]
            or operation.content_hash != source["hash"]
        ):
            return SimpleNamespace(
                status="rejected", result={"status": "rejected", "message": "功能结果不在本次范围"}
            )
        if not isinstance(store, ArtifactStore):
            return SimpleNamespace(
                status="rejected", result={"status": "rejected", "message": "原文读取服务不可用"}
            )
        text = store.read(operation)
    else:
        text = source["content"]
    return SimpleNamespace(
        status="applied",
        result={
            "status": "applied",
            "source_id": source["id"],
            "hash": source["hash"],
            "start": start,
            "end": min(start + length, len(text)),
            "total_chars": len(text),
            "next_start": start + length if start + length < len(text) else None,
            "complete": start == 0 and length >= len(text),
            "text": text[start : start + length],
            "version_id": source.get("version_id"),
        },
    )
