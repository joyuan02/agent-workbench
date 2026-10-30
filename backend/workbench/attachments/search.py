"""Bounded local full-text search of immutable, explicitly granted attachments.

The transient index contains authorized segments only; no global or cross-task
index can return an unselected source. Search snippets are discovery, not reads.
"""

import base64
import json
import re
import sqlite3
from types import SimpleNamespace

from workbench.common import fingerprint
from workbench.errors import DomainError

NAME = "workbench_search_attachments"
MAX_INDEX_BYTES = 24 * 1024 * 1024
MAX_INDEX_SEGMENTS = 50000


def definition():
    return {
        "name": NAME,
        "description": "在本步骤已获准的附件中进行本地关键词/短语检索。只返回发现片段与位置，不表示已读全文。使用结果的 read_arguments 调用 workbench_read_context 后再引用原文。",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1, "maxLength": 500},
                "source_ids": {"type": "array", "maxItems": 20, "items": {"type": "string"}},
                "limit": {"type": "integer", "minimum": 1, "maximum": 20},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    }


def search(session, blobs, sources, query, limit=10):
    from .service import checked_selector, matches, read_frozen, resolve_representation

    if (
        not isinstance(query, str)
        or not query.strip()
        or len(query) > 500
        or type(limit) is not int
        or not 1 <= limit <= 20
    ):
        raise DomainError(
            "attachment_search_arguments", "请填写1至500字符的关键词，结果数量为1至20"
        )
    terms = list(dict.fromkeys(re.findall(r"[^\W_]+", query.casefold(), flags=re.UNICODE)))[:12]
    if not terms:
        raise DomainError("attachment_search_arguments", "请输入文字或数字关键词")
    rows, scopes, byte_count = [], [], 0
    with sqlite3.connect(":memory:") as index:
        index.execute("CREATE VIRTUAL TABLE search_text USING fts5(text, tokenize='trigram')")
        for source in sources:
            ref = source["frozen_ref"]
            window = read_frozen(session, blobs, ref, max_chars=1)
            _, version, representation, data = resolve_representation(
                session, ref["attachment_id"], ref["version_id"], ref["representation_id"], blobs
            )
            selected = [
                s for s in data["segments"] if matches(s, checked_selector(ref.get("selector")))
            ]
            scope = {
                "source_id": source["id"],
                "name": ref["name"],
                "version_id": version.id,
                "representation_id": representation.id,
                "representation_sha256": representation.sha256,
                "parser_status": representation.status,
                "parser_complete": window["parser_complete"],
                "warnings": window["warnings"][:50],
                "warnings_truncated": len(window["warnings"]) > 50,
                "segments": len(selected),
                "indexed_segments": 0,
                "index_complete": True,
            }
            scopes.append(scope)
            for segment in selected:
                text = segment.get("text", "")
                size = len(text.encode())
                if byte_count + size > MAX_INDEX_BYTES or len(rows) >= MAX_INDEX_SEGMENTS:
                    scope["index_complete"] = False
                    continue
                byte_count += size
                rows.append((source, segment))
                index.execute(
                    "INSERT INTO search_text(rowid,text) VALUES (?,?)", (len(rows), text.casefold())
                )
                scope["indexed_segments"] += 1
        candidates = set()
        long_terms = [term for term in terms if len(term) >= 3]
        if long_terms:
            expression = " OR ".join('"' + term.replace('"', '""') + '"' for term in long_terms)
            candidates.update(
                row[0]
                for row in index.execute(
                    "SELECT rowid FROM search_text WHERE search_text MATCH ?", (expression,)
                )
            )
        for term in terms:
            if len(term) < 3:
                candidates.update(
                    row[0]
                    for row in index.execute(
                        "SELECT rowid FROM search_text WHERE instr(text,?)>0", (term,)
                    )
                )
        hits = []
        for row_id in candidates:
            source, segment = rows[row_id - 1]
            text = segment.get("text", "")
            # Locate in original text: casefold may expand characters, so use an
            # escaped case-insensitive regex to preserve original char offsets.
            found = [
                match
                for term in terms
                if (match := re.search(re.escape(term), text, re.IGNORECASE))
            ]
            if not found:
                continue
            match = min(found, key=lambda m: m.start())
            start, end = max(0, match.start() - 100), min(len(text), match.end() + 200)
            ref = source["frozen_ref"]
            selector = {"segment_ids": [segment["id"]]}
            cursor = (
                base64.urlsafe_b64encode(
                    json.dumps(
                        {
                            "hash": ref["representation_sha256"],
                            "scope": fingerprint(
                                {
                                    "frozen": checked_selector(ref.get("selector")),
                                    "requested": selector,
                                }
                            ),
                            "index": 0,
                            "start": start,
                        }
                    ).encode()
                )
                .decode()
                .rstrip("=")
            )
            hits.append(
                {
                    "source_id": source["id"],
                    "name": ref["name"],
                    "version_id": ref["version_id"],
                    "representation_id": ref["representation_id"],
                    "segment_id": segment["id"],
                    "locator": segment.get("locator", {}),
                    "snippet": text[start:end],
                    "start": start,
                    "end": end,
                    "score": len(found),
                    "read_status": "search_snippet_only",
                    "read_arguments": {
                        "source_id": source["id"],
                        "selector": selector,
                        "cursor": cursor,
                        "length": 2000,
                    },
                }
            )
        hits.sort(
            key=lambda item: (-item["score"], item["name"], item["segment_id"], item["start"])
        )
    return {
        "status": "applied",
        "results": hits[:limit],
        "total_matches": len(hits),
        "has_more": len(hits) > limit,
        "scopes": scopes,
        "index_complete": all(s["index_complete"] for s in scopes),
        "result_status": "matches_found" if hits else "no_matching_parsed_text",
        "message": "仅搜索本次授权范围的已解析文字。未命中不证明原件没有该内容；未解析、索引未完成及尚未回读分别保留。请先按 read_arguments 回读再引用。",
    }


def perform(request, call, session, artifacts):
    from .store import BlobStore

    args = call.get("arguments", {})
    try:
        if (
            not isinstance(args, dict)
            or set(args) - {"query", "limit", "source_ids"}
            or session is None
            or artifacts is None
        ):
            raise DomainError("attachment_search_arguments", "检索参数或服务不可用")
        available = {
            k: v
            for k, v in request.get("context_sources", {}).items()
            if v.get("kind") == "attachment"
        }
        identities = args.get("source_ids", list(available))
        if (
            not isinstance(identities, list)
            or not identities
            or len(identities) > 20
            or any(not isinstance(i, str) or i not in available for i in identities)
        ):
            raise DomainError("attachment_scope", "检索来源不在本步骤冻结授权范围内", 403)
        value = search(
            session,
            BlobStore.from_artifacts(artifacts.root),
            [available[i] for i in dict.fromkeys(identities)],
            args.get("query"),
            args.get("limit", 10),
        )
        return SimpleNamespace(status="applied", result=value)
    except DomainError as exc:
        return SimpleNamespace(
            status="rejected",
            result={"status": "rejected", "code": exc.code, "message": exc.message},
        )
