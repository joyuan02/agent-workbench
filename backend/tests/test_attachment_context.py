"""Media stays out of stored requests and never bypasses frozen source scope."""

import json
from copy import deepcopy
from types import SimpleNamespace

import pytest

from workbench.attachments.context import bind_context, media_messages, validate_media_actors
from workbench.attachments.store import BlobStore
from workbench.channels.requests import build_payload
from workbench.channels.schemas import ConnectionConfig
from workbench.errors import DomainError
from workbench.framework.context_policy import ContextPolicy, source_manifest, update_manifest
from workbench.runtime.artifacts import ArtifactStore
from workbench.runtime.context_budget import token_measure
from workbench.runtime.context_tools import perform


def ref(**values):
    return {
        "attachment_id": "a" * 36,
        "version_id": "v" * 36,
        "representation_id": "r" * 36,
        "name": "image.png",
        "sha256": "h",
        "representation_sha256": "rh",
        "selector": {"pages": [2]},
        "include_images": False,
        **values,
    }


def connection(protocol="chat_completions", adapter="native-media", version="3"):
    return ConnectionConfig(
        base_url="http://127.0.0.1:9999",
        default_model="fake-vision",
        protocol=protocol,
        adapter_id=adapter,
        adapter_version=version,
        streaming=False,
        send_temperature=False,
    )


@pytest.mark.parametrize(
    "protocol,image_type,text_type",
    [
        ("chat_completions", "image_url", "text"),
        ("responses", "input_image", "input_text"),
    ],
)
def test_images_hydrate_at_transport_without_mutating_audit_or_native_continuation(
    monkeypatch, settings, database, protocol, image_type, text_type
):
    blobs = BlobStore(settings.resolved_attachment_dir())
    digest, key = blobs.write_bytes(b"verified image fixture")
    seen = []

    def read(_session, _store, frozen, **_kwargs):
        seen.append(frozen)
        return {
            "assets": [
                {
                    "asset_id": "p2",
                    "sha256": digest,
                    "storage_key": key,
                    "mime": "image/png",
                    "size": 22,
                }
            ]
        }

    monkeypatch.setattr("workbench.attachments.service.read_frozen", read)
    continuation = {"type": "reasoning", "id": "opaque", "encrypted_content": "preserve"}
    request = {
        "attachment_media": [{"source_id": "selected", "frozen_ref": ref(include_images=True)}],
        "messages": [
            {"role": "system", "content": "rules"},
            {"role": "user", "content": "frozen text"},
            continuation,
        ],
        "effective_runtime": {"profile": {"vision": True, "max_images": 2}},
    }
    before = deepcopy(request)
    messages = media_messages(request, database, settings, connection(protocol))
    assert messages[1]["content"][0] == {"type": text_type, "text": "frozen text"}
    assert messages[1]["content"][1]["type"] == image_type
    assert "data:image/png;base64," in json.dumps(messages)
    assert request == before and "base64" not in json.dumps(request)
    assert messages[-1] == continuation and seen[0]["selector"] == {"pages": [2]}


def test_image_hash_mismatch_stops_before_transport(monkeypatch, settings, database):
    blobs = BlobStore(settings.resolved_attachment_dir())
    digest, key = blobs.write_bytes(b"original")
    blobs._path(key).write_bytes(b"changed")
    monkeypatch.setattr(
        "workbench.attachments.service.read_frozen",
        lambda *_a, **_k: {
            "assets": [
                {
                    "asset_id": "image",
                    "sha256": digest,
                    "storage_key": key,
                    "mime": "image/png",
                    "size": 8,
                }
            ]
        },
    )
    request = {
        "attachment_media": [{"source_id": "s", "frozen_ref": ref()}],
        "messages": [{"role": "user", "content": "text"}],
        "effective_runtime": {"profile": {"vision": True}},
    }
    with pytest.raises(DomainError, match="哈希"):
        media_messages(request, database, settings, connection())


def test_oversize_image_request_is_rejected_before_reading_or_base64(
    monkeypatch, settings, database
):
    monkeypatch.setattr("workbench.policies.MAX_REQUEST_BYTES", 5000)
    monkeypatch.setattr(
        "workbench.attachments.service.read_frozen",
        lambda *_a, **_k: {
            "assets": [
                {
                    "asset_id": "large",
                    "sha256": "hash",
                    "storage_key": "never-read",
                    "mime": "image/png",
                    "size": 4000,
                }
            ]
        },
    )

    def forbidden(*_args, **_kwargs):
        raise AssertionError("oversize payload must not allocate image bytes")

    monkeypatch.setattr(BlobStore, "read_bytes", forbidden)
    request = {
        "attachment_media": [{"source_id": "s", "frozen_ref": ref()}],
        "messages": [{"role": "user", "content": "text"}],
        "effective_runtime": {"profile": {"vision": True}},
    }
    with pytest.raises(DomainError) as caught:
        media_messages(request, database, settings, connection())
    assert caught.value.code == "request_resource_limit"


@pytest.mark.parametrize("vision", [None, False])
def test_unknown_or_disabled_vision_is_rejected_before_execution(vision):
    plan = {
        "participants": [
            {
                "member_id": "one",
                "effective_runtime": {
                    "profile": {"vision": vision},
                    "adapter_version": "native-media/3",
                },
            }
        ],
        "steps": [{"member_id": "one"}],
    }
    with pytest.raises(DomainError) as caught:
        validate_media_actors([ref(include_images=True)], plan)
    assert caught.value.code == "model_vision_unknown"


def test_old_adapter_cannot_silently_accept_image_parts():
    messages = [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "inspect"},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
            ],
        }
    ]
    with pytest.raises(DomainError) as caught:
        build_payload(
            connection(adapter="native-text", version="2"),
            messages,
            "fake",
            0,
            100,
            profile={"vision": True},
        )
    assert caught.value.code == "media_adapter_required"


def test_text_successor_excluding_attachment_does_not_require_vision():
    plan = {
        "participants": [
            {
                "member_id": "visual",
                "effective_runtime": {
                    "profile": {"vision": True},
                    "adapter_version": "native-media/3",
                },
            },
            {
                "member_id": "text",
                "effective_runtime": {
                    "profile": {"vision": False},
                    "adapter_version": "native-text/2",
                },
            },
        ],
        "steps": [
            {"member_id": "visual"},
            {"member_id": "text", "context_policy": {"reference_ids": []}},
        ],
    }
    validate_media_actors([ref(include_images=True)], plan)
    plan["steps"][1]["context_policy"]["reference_ids"] = [ref()["attachment_id"]]
    with pytest.raises(DomainError):
        validate_media_actors([ref(include_images=True)], plan)


def test_image_wire_bytes_are_not_reported_as_text_token_count():
    measured = token_measure(
        {"content": [{"type": "input_image", "image_url": "data:image/png;base64," + "A" * 100000}]}
    )
    assert measured["bytes"] > 100000
    assert measured["estimate"] < 100 and measured["image_tokens"] is None
    assert measured["image_count"] == 1 and not measured["exact"]


def test_strict_reference_selection_does_not_load_excluded_attachments(monkeypatch, tmp_path):
    loaded = []

    def read(_session, _store, frozen, **_kwargs):
        loaded.append(frozen["attachment_id"])
        return {
            "segments": [{"id": "s", "locator": {"page": 2}, "text": "selected"}],
            "text": "selected",
            "complete": False,
            "next_cursor": "next",
            "coverage": {},
        }

    monkeypatch.setattr("workbench.attachments.service.read_frozen", read)
    policy = ContextPolicy(mode="strict", reference_ids=["allowed"])
    sources, documents, media = bind_context(
        None,
        ArtifactStore(tmp_path),
        [
            ref(attachment_id="excluded"),
            ref(attachment_id="allowed"),
        ],
        policy,
    )
    assert loaded == ["allowed"] and len(documents) == 1 and not media
    manifest = source_manifest(policy, sources, {"attachments": documents})
    assert manifest["version"] == 2 and not manifest["loaded"]["attachments"][0]["complete"]
    assert manifest["sources"][0]["selector"] == {"pages": [2]}


def test_attachment_cursor_and_read_receipt_preserve_exact_locators(monkeypatch, tmp_path):
    frozen = ref()
    identity = "attachment:" + frozen["version_id"] + ":" + frozen["representation_id"]
    source = {"id": identity, "kind": "attachment", "hash": "h", "frozen_ref": frozen}
    request = {
        "context_sources": {identity: source},
        "context_manifest": {
            "version": 2,
            "sources": [{"id": identity, "access": "partially_loaded"}],
        },
    }

    def read(_session, _store, selected, **kwargs):
        assert selected == frozen and kwargs["cursor"] == "frozen-cursor"
        return {
            "segments": [{"id": "node2", "locator": {"page": 2}}],
            "text": "read",
            "complete": False,
            "next_cursor": "last",
        }

    monkeypatch.setattr("workbench.attachments.service.read_frozen", read)
    result = perform(
        request,
        {"arguments": {"source_id": identity, "cursor": "frozen-cursor"}},
        session=SimpleNamespace(),
        store=ArtifactStore(tmp_path),
    )
    assert result.status == "applied"
    request["tool_receipts"] = [{"status": "applied", "result": result.result}]
    update_manifest(request)
    receipt = request["context_manifest"]["reads"][identity][0]
    assert receipt["segments"] == [{"id": "node2", "locator": {"page": 2}}]
    assert not receipt["complete"] and receipt["next_cursor"] == "last"
    assert (
        perform(
            request,
            {"arguments": {"source_id": identity, "start": 1}},
            session=SimpleNamespace(),
            store=ArtifactStore(tmp_path),
        ).status
        == "rejected"
    )
