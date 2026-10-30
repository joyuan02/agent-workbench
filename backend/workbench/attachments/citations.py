"""Exact, received character spans in immutable attachment representations."""

import re
from urllib.parse import parse_qs, quote, unquote, urlsplit

from workbench.common import fingerprint
from workbench.errors import DomainError

UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
SOURCE = re.compile(rf"attachment:{UUID}:{UUID}")
ANCHOR = re.compile(rf"/({UUID})/({UUID})/([A-Za-z0-9._:%-]{{1,600}})")
MAX_QUOTE = 2000


def citation_href(identity, segment_id, start, end):
    _, version, representation = identity.split(":")
    return f"#attachment/{version}/{representation}/{quote(segment_id, safe='')}?start={start}&end={end}"


def decorate_window(window):
    identity = window.get("source_id")
    if not identity:
        return window
    for segment in window.get("segments", []):
        start, end = segment.get("start", 0), segment.get("end", len(segment.get("text", "")))
        if end > start:
            segment["citation_href"] = citation_href(
                identity, segment["id"], start, min(end, start + MAX_QUOTE)
            )
    return window


def prose(content):
    # Code examples are not citations; both backtick and tilde fences are handled.
    lines, fence = [], None
    for line in content.splitlines(keepends=True):
        match = re.match(r"^\s{0,3}(`{3,}|~{3,})", line)
        if fence:
            if match and match[1][0] == fence[0] and len(match[1]) >= len(fence):
                fence = None
            continue
        if match:
            fence = match[1]
            continue
        lines.append(line)
    return re.sub(r"(`+)[\s\S]*?\1", "", "".join(lines))


def parse_anchor(href):
    if not href.startswith("#attachment/"):
        raise ValueError()
    parsed = urlsplit(href[11:])
    match = ANCHOR.fullmatch(parsed.path)
    query = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
    if not match or set(query) != {"start", "end"} or any(len(v) != 1 for v in query.values()):
        raise ValueError()
    start, end = int(query["start"][0]), int(query["end"][0])
    segment = unquote(match[3])
    if (
        not re.fullmatch(r"[A-Za-z0-9._:-]{1,200}", segment)
        or not 0 <= start < end <= start + MAX_QUOTE
    ):
        raise ValueError()
    return f"attachment:{match[1]}:{match[2]}", segment, start, end


def received_spans(request, identity):
    manifest = request.get("context_manifest") or {}
    result = list(
        (request.get("context_sources", {}).get(identity) or {}).get("loaded_segments", [])
    )
    for item in manifest.get("loaded", {}).get("attachments", []):
        if item.get("source_id") == identity:
            result.extend(item.get("segments", []))
    for item in manifest.get("reads", {}).get(identity, []):
        result.extend(item.get("segments", []))
    return result


def covered(segments, identity, start, end):
    position = start
    for item in sorted(
        (
            s
            for s in segments
            if s.get("id") == identity and type(s.get("start")) is int and type(s.get("end")) is int
        ),
        key=lambda s: s["start"],
    ):
        if item["start"] > position:
            break
        position = max(position, item["end"])
        if position >= end:
            return True
    return False


def resolve_quote(session, store, reference, segment_id, start, end):
    from .service import read_frozen, resolve_representation

    allowed = read_frozen(
        session, store, reference, selector={"segment_ids": [segment_id]}, max_chars=1
    )
    if not any(s["id"] == segment_id for s in allowed["segments"]):
        raise DomainError("attachment_scope", "引用片段不在固定授权范围内", 403)
    _, version, representation, data = resolve_representation(
        session,
        reference["attachment_id"],
        reference["version_id"],
        reference["representation_id"],
        store,
    )
    segment = next(s for s in data["segments"] if s["id"] == segment_id)
    text = segment.get("text", "")
    if not 0 <= start < end <= len(text) or end - start > MAX_QUOTE:
        raise DomainError("attachment_citation_range", "引用文字范围无效")
    return {
        "name": version.filename,
        "version": version.version,
        "sha256": version.sha256,
        "representation_sha256": representation.sha256,
        "locator": segment.get("locator", {}),
        "kind": segment.get("kind", "text"),
        "quote": text[start:end],
        "before": text[max(0, start - 250) : start],
        "after": text[end : end + 250],
        "start": start,
        "end": end,
        "segment_id": segment_id,
    }


def receipts(content, request, session=None, store=None):
    text = prose(content)
    precise, seen = [], set()
    for href in re.findall(r"\]\((#attachment/[^\s)]{1,1000})\)", text):
        try:
            identity, segment, start, end = parse_anchor(href)
        except (ValueError, TypeError):
            raise DomainError(
                "delivery_incomplete", "附件精确引用格式无效，请使用片段提供的 citation_href"
            ) from None
        if href in seen:
            continue
        if len(precise) >= 100:
            raise DomainError("delivery_incomplete", "精确引用超过 100 条，请精简引用")
        seen.add(href)
        source = request.get("context_sources", {}).get(identity)
        if (
            not source
            or source.get("kind") != "attachment"
            or not covered(received_spans(request, identity), segment, start, end)
        ):
            raise DomainError(
                "delivery_incomplete",
                "附件引用超出本步骤实际载入或回读的文字范围，请回读原文后引用",
            )
        if session is None or store is None:
            raise DomainError("attachment_read_unavailable", "无法核对引用原文")
        try:
            detail = resolve_quote(session, store, source["frozen_ref"], segment, start, end)
        except DomainError as exc:
            raise DomainError(
                "delivery_incomplete", "附件引用无法在固定版本及授权范围内核对：" + exc.message
            ) from exc
        precise.append(
            {
                "id": fingerprint(href),
                "href": href,
                "source_id": identity,
                "reference": source["frozen_ref"],
                "semantic_support": "not_verified",
                "position_verified": True,
                **{k: v for k, v in detail.items() if k not in ("before", "after")},
            }
        )
    for identity in sorted(set(SOURCE.findall(text))):
        if any(c["source_id"] == identity for c in precise):
            continue
        source = request.get("context_sources", {}).get(identity)
        if not source or source.get("kind") != "attachment":
            raise DomainError(
                "attachment_citation_scope", "附件引用不在本步骤授权范围：" + identity
            )
        precise.append(
            {
                "source_id": identity,
                "sha256": source["hash"],
                "representation_id": source["representation_id"],
                "representation_sha256": source["representation_sha256"],
                "selector": source["selector"],
                "semantic_support": "not_verified",
            }
        )
    return precise
