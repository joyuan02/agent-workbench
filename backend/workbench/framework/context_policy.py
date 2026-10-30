"""Explicit source selection. Strictness follows provenance, not the role name."""

from copy import deepcopy
from typing import Literal

from pydantic import Field

from workbench.common import StrictModel, fingerprint, now


class ContextPolicy(StrictModel):
    mode: Literal["strict", "dependencies", "shared"] = "dependencies"
    reference_ids: list[str] | None = Field(default=None, max_length=60)
    memory_entry_ids: list[str] | None = Field(default=None, max_length=64)


def effective_policy(inputs, definition):
    return ContextPolicy.model_validate(
        definition.get("context_policy") or inputs.get("context_policy") or {}
    )


def select_memory(memory, policy, step_id):
    if not memory:
        return None
    result = deepcopy(memory)
    sources = {s["id"].removeprefix("memory:"): s for s in result.get("sources", [])}
    explicit = set(policy.memory_entry_ids or [])

    def allowed(entry):
        if entry.get("status") in ("rejected", "superseded"):
            return False
        if entry.get("valid_until") is not None and entry["valid_until"] <= now():
            return False
        if policy.memory_entry_ids is not None and entry["id"] not in explicit:
            return False
        if entry["id"] in explicit:
            return True
        if entry.get("scope", "task") != "task" and entry.get("branch_id") != step_id:
            return False
        if policy.mode != "strict":
            return True
        if entry.get("branch_id") not in (None, step_id):
            return False
        # Owner adoption can change scope to task, never the original branch provenance.
        return all(
            source_id in sources and sources[source_id].get("branch_id") in (None, step_id)
            for source_id in entry.get("sources", [])
        ) and bool(entry.get("sources"))

    document = result["document"]
    document["entries"] = [e for e in document.get("entries", []) if allowed(e)]
    document["artifacts"] = [
        a
        for a in document.get("artifacts", [])
        if a.get("scope") == "task" and (policy.mode != "strict" or a.get("step_id") == step_id)
    ]
    selected_sources = {i for e in document["entries"] for i in e.get("sources", [])}
    result["sources"] = [s for identity, s in sources.items() if identity in selected_sources]
    result["checksum"] = fingerprint(document)
    return result


def source_manifest(policy, sources, payload):
    attachment_sources = [s for s in sources.values() if s.get("kind") == "attachment"]
    return {
        "version": 2 if attachment_sources else 1,
        "policy": policy.model_dump(),
        "sources": [
            {
                "id": identity,
                "kind": s["kind"],
                "name": s.get("name", ""),
                "hash": s.get("hash"),
                "access": s.get("access", "available"),
                "scope": s.get("scope", "step"),
                **(
                    {
                        k: s.get(k)
                        for k in (
                            "version_id",
                            "representation_id",
                            "representation_sha256",
                            "selector",
                            "loaded_segments",
                            "coverage",
                            "parser_status",
                            "parser_complete",
                            "pagination_complete",
                        )
                    }
                    if s.get("kind") == "attachment"
                    else {}
                ),
            }
            for identity, s in sorted(sources.items())
        ],
        "loaded": {
            "message_ids": [m["id"] for m in payload.get("discussion_snapshot", [])],
            "reference_ids": [r["id"] for r in payload.get("explicit_references", [])],
            "artifact_ids": [r["id"] for r in payload.get("committed_upstream_artifacts", [])],
            **(
                {
                    "attachments": [
                        {
                            "source_id": entry["source_id"],
                            "version_id": entry["version_id"],
                            "representation_id": entry["representation_id"],
                            "segments": [
                                {
                                    k: segment[k]
                                    for k in ("id", "locator", "start", "end", "complete")
                                    if k in segment
                                }
                                for segment in entry.get("segments", [])
                            ],
                            "complete": entry.get("complete", False),
                        }
                        for entry in payload.get("attachments", [])
                    ]
                }
                if attachment_sources
                else {}
            ),
            "memory_entry_ids": [
                e["id"]
                for e in (payload.get("task_memory") or {}).get("document", {}).get("entries", [])
            ],
        },
    }


def update_manifest(request):
    """The audit lists actual tool reads separately from bound, unread sources."""
    manifest = request.get("context_manifest")
    if not manifest:
        return
    reads = {}
    for receipt in request.get("tool_receipts", []):
        result = receipt.get("result", {})
        if receipt.get("status") == "applied" and result.get("source_id"):
            reads.setdefault(result["source_id"], []).append(
                {
                    k: result[k]
                    for k in (
                        "start",
                        "end",
                        "complete",
                        "version_id",
                        "representation_id",
                        "representation_sha256",
                        "next_cursor",
                        "coverage",
                        "parser_status",
                        "parser_complete",
                        "pagination_complete",
                    )
                    if k in result
                }
                | (
                    {
                        "segments": [
                            {
                                k: segment[k]
                                for k in ("id", "locator", "start", "end", "complete")
                                if k in segment
                            }
                            for segment in result.get("segments", [])
                        ]
                    }
                    if "segments" in result
                    else {}
                )
            )
    manifest["reads"] = reads
    existing = {s["id"]: s for s in manifest["sources"]}
    for identity, source in request.get("context_sources", {}).items():
        if identity not in existing:
            manifest["sources"].append(
                {
                    "id": identity,
                    "kind": source["kind"],
                    "name": source.get("name", ""),
                    "hash": source.get("hash"),
                    "access": "available",
                    "scope": source.get("scope", "step"),
                }
            )
    for source in manifest["sources"]:
        if source["id"] in reads and source["access"] != "loaded":
            source["access"] = "read"
