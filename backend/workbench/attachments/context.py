"""Bridge immutable attachment versions to bounded context and image input.

Requests persist references and coverage only. Image bytes are resolved and
verified immediately before transport, never placed in step audit JSON.
"""

from copy import deepcopy

from workbench.errors import DomainError


def source_id(ref):
    return "attachment:" + ref["version_id"] + ":" + ref["representation_id"]


def validate_media_actors(refs, plan, *, context_policy=None):
    if not any(ref.get("include_images") for ref in refs):
        return
    participants = {p["member_id"]: p for p in plan.get("participants", [])}
    for step in plan.get("steps", []):
        if step.get("gate"):
            continue
        policy = step.get("context_policy") or context_policy or {}
        allowed = policy.get("reference_ids")
        selected = [ref for ref in refs if allowed is None or ref["attachment_id"] in allowed]
        if not any(ref.get("include_images") for ref in selected):
            continue
        actor = step.get("actor_snapshot") or participants.get(step["member_id"], {})
        runtime = actor.get("effective_runtime") or {}
        profile = runtime.get("profile") or {}
        if profile.get("vision") is not True:
            raise DomainError(
                "model_vision_unknown", "视觉读取需要所选成员的模型能力档案明确支持图像输入"
            )
        if runtime.get("adapter_version") != "native-media/3":
            raise DomainError(
                "media_adapter_required", "视觉读取需要选择 native-media/3 模型适配器"
            )


def bind_context(session, artifacts, refs, policy):
    from workbench.attachments.service import read_frozen
    from workbench.attachments.store import BlobStore

    blobs = BlobStore.from_artifacts(artifacts.root)
    sources, documents, media = {}, [], []
    for ref in refs:
        if policy.reference_ids is not None and ref["attachment_id"] not in policy.reference_ids:
            continue
        window = read_frozen(session, blobs, ref, limit=20, max_chars=16000)
        from .citations import decorate_window

        decorate_window(window)
        identity = source_id(ref)
        sources[identity] = {
            "id": identity,
            "kind": "attachment",
            "name": ref["name"],
            "hash": ref["sha256"],
            "version_id": ref["version_id"],
            "representation_id": ref["representation_id"],
            "representation_sha256": ref["representation_sha256"],
            "frozen_ref": deepcopy(ref),
            "selector": ref.get("selector", {}),
            "access": "loaded" if window.get("complete") else "partially_loaded",
            "loaded_segments": [
                {
                    k: segment[k]
                    for k in ("id", "locator", "start", "end", "complete")
                    if k in segment
                }
                for segment in window.get("segments", [])
            ],
            "coverage": window.get("coverage", {}),
            "warnings": window.get("warnings", []),
            "total_segments": window.get("total_segments"),
            "parser_status": window.get("parser_status", ref.get("status", "unknown")),
            "parser_complete": window.get("parser_complete", False),
            "pagination_complete": window.get("pagination_complete", window.get("complete", False)),
            "scope": "explicit_input",
        }
        documents.append(
            {
                "source_id": identity,
                "name": ref["name"],
                "version_id": ref["version_id"],
                "representation_id": ref["representation_id"],
                "sha256": ref["sha256"],
                "selector": ref.get("selector", {}),
                "segments": window.get("segments", []),
                "text": window.get("text", ""),
                "next_cursor": window.get("next_cursor"),
                "complete": window.get("complete", False),
                "pagination_complete": window.get(
                    "pagination_complete", window.get("complete", False)
                ),
                "parser_complete": window.get("parser_complete", False),
                "parser_status": window.get("parser_status", ref.get("status", "unknown")),
                "coverage": window.get("coverage", {}),
                "warnings": window.get("warnings", []),
                "image_input": bool(ref.get("include_images")),
                "image_previews": [
                    {
                        "asset_id": asset.get("asset_id"),
                        "sha256": asset.get("sha256"),
                        "locator": asset.get("locator", {}),
                        "metadata": asset.get("metadata", {}),
                    }
                    for asset in window.get("assets", [])
                ]
                if ref.get("include_images")
                else [],
            }
        )
        if ref.get("include_images"):
            media.append({"source_id": identity, "frozen_ref": deepcopy(ref)})
    return sources, documents, media


def read_source(session, artifacts, source, args):
    from workbench.attachments.service import read_frozen
    from workbench.attachments.store import BlobStore

    if session is None or artifacts is None:
        raise DomainError("attachment_read_unavailable", "附件读取服务不可用")
    if args.get("start", 0) != 0:
        raise DomainError(
            "attachment_cursor", "附件请使用返回的 next_cursor 继续读取，不使用字符 start"
        )
    result = read_frozen(
        session,
        BlobStore.from_artifacts(artifacts.root),
        source["frozen_ref"],
        cursor=args.get("cursor"),
        max_chars=args.get("length", 16000),
        selector=args.get("selector"),
    )
    from .citations import decorate_window

    return decorate_window({**result, "status": "applied", "source_id": source["id"]})


def media_messages(request, database, settings, config, *, with_receipts=False):
    """Hydrate only selected, locally verified image assets at the send boundary."""
    media = request.get("attachment_media", [])
    if not media:
        return (request["messages"], []) if with_receipts else request["messages"]
    import json
    from base64 import b64encode

    from workbench.attachments.service import read_frozen
    from workbench.attachments.store import BlobStore
    from workbench.policies import MAX_REQUEST_BYTES

    profile = (request.get("effective_runtime") or {}).get("profile") or {}
    if profile.get("vision") is not True:
        raise DomainError("model_vision_unknown", "模型未明确配置图像输入能力，未发送请求")
    if config.adapter_id != "native-media" or config.adapter_version != "3":
        raise DomainError("media_adapter_required", "媒体输入需要 native-media/3 适配器")
    if database is None:
        raise DomainError("attachment_read_unavailable", "媒体输入缺少冻结来源读取服务")
    blobs = BlobStore(settings.resolved_attachment_dir())
    maximum = min(profile.get("max_images") or 8, 20)
    byte_limit = min(profile.get("max_image_bytes") or 10 * 1024 * 1024, 20 * 1024 * 1024)
    parts, receipts, seen = [], [], set()
    wire_size = (
        len(
            json.dumps(
                {"messages": request["messages"], "tools": request.get("tools", [])},
                ensure_ascii=False,
            ).encode("utf-8")
        )
        + 4096
    )
    with database.transaction() as session:
        for entry in media:
            result = read_frozen(session, blobs, entry["frozen_ref"], max_chars=1)
            images = [
                asset
                for asset in result.get("assets", [])
                if asset.get("mime") in ("image/png", "image/jpeg", "image/webp")
            ]
            if not images:
                raise DomainError(
                    "attachment_image_unavailable",
                    "所选附件范围没有可用图像，请选择有预览的页面或图片",
                )
            for asset in images:
                key = (entry["source_id"], asset["asset_id"])
                if key in seen:
                    continue
                seen.add(key)
                if len(parts) >= maximum:
                    raise DomainError(
                        "model_image_limit", "所选图像数量超过模型或平台上限，请缩小读取范围"
                    )
                size = asset.get("size")
                if type(size) is not int or not 0 < size <= byte_limit:
                    raise DomainError(
                        "model_image_size", "所选图像超过模型或平台字节上限，请选择较小预览或范围"
                    )
                wire_size += 4 * ((size + 2) // 3) + 256
                if wire_size > MAX_REQUEST_BYTES:
                    raise DomainError(
                        "request_resource_limit", "图片和正文合计超出请求上限，请减少本次图像范围"
                    )
                data = blobs.read_bytes(asset["storage_key"], asset["sha256"], max_bytes=byte_limit)
                receipts.append(
                    {
                        "source_id": entry["source_id"],
                        "asset_id": asset["asset_id"],
                        "sha256": asset["sha256"],
                        "mime": asset["mime"],
                        "locator": asset.get("locator", {}),
                        "metadata": asset.get("metadata", {}),
                        "version_id": entry["frozen_ref"]["version_id"],
                        "representation_id": entry["frozen_ref"]["representation_id"],
                    }
                )
                url = "data:" + asset["mime"] + ";base64," + b64encode(data).decode("ascii")
                parts.append(
                    {"type": "input_image", "image_url": url}
                    if config.protocol == "responses"
                    else {"type": "image_url", "image_url": {"url": url}}
                )
    messages = deepcopy(request["messages"])
    # Only the original normalized user input is changed. Native continuation
    # items are preserved byte-for-byte in their own protocol.
    target = next((m for m in messages if m.get("role") == "user"), None)
    if not target or not isinstance(target.get("content"), str):
        raise DomainError("media_message_contract", "媒体输入缺少规范化用户消息")
    text_type = "input_text" if config.protocol == "responses" else "text"
    target["content"] = [{"type": text_type, "text": target["content"]}, *parts]
    return (messages, receipts) if with_receipts else messages


def citation_receipts(content, request, session=None, store=None):
    """Validate source identity and authorization; semantic support is separate."""
    from .citations import receipts

    return receipts(content, request, session, store)
