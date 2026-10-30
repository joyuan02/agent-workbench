"""Immutable web evidence is shared only through declared artifact bindings."""

import re

from sqlalchemy import select

from workbench.errors import DomainError
from workbench.resources.models import WebSource
from workbench.runtime.models import Artifact


def add_web_sources(session, request, run_id, step_id, input_ids=()):
    bindings = {}
    for identity in input_ids:
        artifact = session.get(Artifact, identity)
        if artifact:
            for citation in artifact.validation.get("web_citations", []):
                bindings[citation["source_id"]] = identity
    own = list(
        session.scalars(
            select(WebSource).where(WebSource.issue_run_id == run_id, WebSource.step_id == step_id)
        )
    )
    rows = {"web:" + r.id: r for r in own}
    for identity in bindings:
        if identity.startswith("web:"):
            row = session.get(WebSource, identity[4:])
            if row:
                rows[identity] = row
    for identity, row in rows.items():
        request.setdefault("context_sources", {})[identity] = {
            "id": identity,
            "kind": "web",
            "name": row.title,
            "hash": row.content_hash,
            "web_source_id": row.id,
            "run_id": run_id,
            "step_id": step_id,
            "binding_artifact_id": bindings.get(identity),
            "url": row.url,
        }


def read_web_source(session, store, source, request):
    row = session.get(WebSource, source["web_source_id"])
    if not row or row.content_hash != source["hash"]:
        raise DomainError("web_integrity", "网页快照不存在或哈希不匹配", 403)
    own = row.issue_run_id == source["run_id"] and row.step_id == source["step_id"]
    binding = source.get("binding_artifact_id")
    artifact = session.get(Artifact, binding) if binding in request.get("input_ids", []) else None
    inherited = artifact and any(
        c["source_id"] == source["id"] for c in artifact.validation.get("web_citations", [])
    )
    if not own and not inherited:
        raise DomainError("web_source_scope", "网页来源不在本步骤或明确继承的成果中", 403)
    return store.read(row)


def validate_citations(session, run, step, content, input_ids):
    request = {"input_ids": input_ids}
    add_web_sources(session, request, run.id, step.id, input_ids)
    ids = set(re.findall(r"web:[0-9a-f-]{36}", content))
    citations = []
    for identity in sorted(ids):
        source = request.get("context_sources", {}).get(identity)
        row = session.get(WebSource, identity[4:])
        if not source and row:
            from workbench.resources.scopes import check_cases

            readable = any(
                c.target_run_id == row.issue_run_id and "content" in c.categories
                for c in check_cases(session, run)
            )
            if readable:
                citations.append(
                    {
                        "source_id": identity,
                        "hash": row.content_hash,
                        "url": row.url,
                        "read_status": "task_reference_only",
                        "semantic_support": "not_verified",
                    }
                )
                continue
        if not source or not row or row.kind != "page":
            raise DomainError("citation_invalid", "引用不是本步骤可读的正文快照：" + identity)
        spans = []
        for match in re.finditer(re.escape(identity) + r"@(\d+):(\d+)", content):
            start, end = int(match[1]), int(match[2])
            if not 0 <= start < end <= row.metadata_json.get("total_chars", 0):
                raise DomainError("citation_span", "网页引用片段超出保存正文范围：" + identity)
            spans.append({"start": start, "end": end})
        citations.append(
            {
                "source_id": identity,
                "hash": row.content_hash,
                "url": row.url,
                "fetched_at": row.created_at,
                "read_status": row.metadata_json.get("read_status"),
                "semantic_support": "not_verified",
                "spans": spans,
            }
        )
    if run.manifest.get("inputs", {}).get("research", {}).get("require_evidence") and not any(
        c.get("read_status") == "extracted" for c in citations
    ):
        raise DomainError(
            "evidence_required", "本任务要求查证，交付尚无已读取正文快照的有效引用；草稿已保留"
        )
    return citations
