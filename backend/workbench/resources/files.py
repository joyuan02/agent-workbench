"""Immutable exported files belong to deliveries, not mutable remote directories."""

import base64
import hashlib
import json
from pathlib import PurePosixPath
from types import SimpleNamespace

from sqlalchemy import select

from workbench.capabilities.models import CapabilityOperation
from workbench.errors import DomainError


def decode_file(payload):
    if (
        not isinstance(payload, dict)
        or not all(isinstance(payload.get(k), str) for k in ("path", "content", "hash"))
        or payload.get("encoding", "utf-8") not in ("utf-8", "base64")
    ):
        raise DomainError("export_schema", "导出文件结构无效")
    path = PurePosixPath(payload["path"])
    if path.is_absolute() or ".." in path.parts or "\\" in str(path) or str(path) in ("", "."):
        raise DomainError("export_path", "导出文件路径无效")
    data = (
        base64.b64decode(payload["content"], validate=True)
        if payload.get("encoding") == "base64"
        else payload["content"].encode("utf-8")
    )
    if len(data) > 1024 * 1024 or hashlib.sha256(data).hexdigest() != payload["hash"]:
        raise DomainError("export_integrity", "导出文件大小或哈希校验失败")
    return data


def save_file(store, payload):
    decode_file(payload)
    digest, key = store.write(json.dumps(payload, ensure_ascii=False))
    return {
        "path": payload["path"],
        "file_hash": payload["hash"],
        "encoding": payload["encoding"],
        "content_hash": digest,
        "storage_key": key,
    }


def read_file(store, ref):
    payload = json.loads(store.read(SimpleNamespace(**ref)))
    if payload["path"] != ref["path"] or payload["hash"] != ref["file_hash"]:
        raise DomainError("export_integrity", "文件索引与正文不一致")
    return decode_file(payload)


def collected_files(session, store, step_id):
    files = {}
    operations = session.scalars(
        select(CapabilityOperation)
        .where(
            CapabilityOperation.step_id == step_id,
            CapabilityOperation.capability_id == "workspace.collect",
            CapabilityOperation.status == "applied",
        )
        .order_by(CapabilityOperation.finished_at)
    )
    for operation in operations:
        if operation.storage_key:
            for payload in json.loads(store.read(operation)).get("files", []):
                files[payload["path"]] = save_file(store, payload)
    return list(files.values())


def command_evidence(session, store, step_id):
    rows = session.scalars(
        select(CapabilityOperation)
        .where(
            CapabilityOperation.step_id == step_id,
            CapabilityOperation.capability_id == "workspace.run",
            CapabilityOperation.status == "applied",
        )
        .order_by(CapabilityOperation.finished_at)
    )
    return [
        {
            "operation_id": o.id,
            "argv": o.arguments["argv"],
            **{
                k: v
                for k, v in json.loads(store.read(o)).items()
                if k in ("status", "exit_code", "validation", "workspace_hash", "profile_hash")
            },
        }
        for o in rows
        if o.storage_key
    ]
