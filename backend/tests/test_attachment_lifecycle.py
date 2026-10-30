"""Observable deletion, immutable history, duplicate uploads and cleanup fencing."""

import asyncio
import json
import threading

from sqlalchemy import func, select

from tests.test_attachments import document, ref, room, upload
from workbench.attachments.jobs import AttachmentJobRunner
from workbench.attachments.lifecycle import collect
from workbench.attachments.locking import guard
from workbench.attachments.models import AttachmentJob, AttachmentRepresentation, AttachmentVersion
from workbench.attachments.store import BlobStore


def finish(database, settings, text="VISIBLE BODY"):
    runner = AttachmentJobRunner(database, settings)
    lease = runner.claim()
    runner.finish(lease, status="succeeded", document=document(text))
    runner.release_cleanup(lease)
    with database.transaction() as session:
        version = session.get(AttachmentVersion, lease.version_id)
        return version.current_representation_id


def remove(client, value, action="delete"):
    return client.post(
        f"/api/attachments/{value['id']}/removal",
        json={"action": action, "expected_revision": value["revision"]},
    )


def collect_now(database, settings):
    store = BlobStore(settings.resolved_attachment_dir())
    with guard(store.root), database.transaction() as session:
        return collect(session, store)


def test_unused_delete_cancels_queue_and_reclaims_original(client, database, settings):
    source = room(client)
    value = upload(client, source).json()
    path = BlobStore(settings.resolved_attachment_dir()).root / (value["sha256"] + ".blob")
    assert path.is_file()
    assert remove(client, value).json()["state"] == "deleting"
    assert client.get(f"/api/conversations/{source['id']}/attachments").json() == []
    assert client.get(f"/api/attachments/{value['id']}/versions/1/original").status_code == 404
    assert collect_now(database, settings) == 1
    assert not path.exists()
    assert client.get(f"/api/attachments/{value['id']}/lifecycle").json()["state"] == "deleted"
    assert remove(client, value).status_code == 409


def test_delete_collects_ready_original_and_representation(client, database, settings):
    source = room(client)
    value = upload(client, source).json()
    identity = finish(database, settings)
    with database.transaction() as session:
        key = session.get(AttachmentRepresentation, identity).storage_key
    assert remove(client, value).status_code == 200
    assert collect_now(database, settings) == 1
    assert not (settings.resolved_attachment_dir() / key).exists()


def test_reference_blocks_delete_but_hide_keeps_history_readable(client, database, settings):
    source = room(client)
    value = upload(client, source).json()
    identity = finish(database, settings)
    sent = client.post(
        f"/api/conversations/{source['id']}/messages",
        json={
            "content": "Keep source",
            "execute": False,
            "attachment_refs": [ref(value, identity)],
        },
        headers={"Idempotency-Key": "keep-history"},
    )
    assert sent.status_code == 202, sent.text
    current = client.get(f"/api/conversations/{source['id']}/attachments").json()[0]
    assert current["referenced"] is True
    assert remove(client, current).json()["code"] == "attachment_referenced"
    assert remove(client, current, "hide").json()["history_retained"] is True
    assert collect_now(database, settings) == 0
    assert client.get(f"/api/conversations/{source['id']}/attachments").json() == []
    assert client.get(f"/api/attachments/{value['id']}/versions/1/original").content == b"one\ntwo"
    content = client.get(
        f"/api/attachments/{value['id']}/versions/1/representations/{identity}/content"
    )
    assert content.status_code == 200 and "VISIBLE BODY" in content.json()["text"]
    history = client.get(f"/api/conversations/{source['id']}").json()
    assert history["messages"][0]["attachment_refs"][0]["representation_id"] == identity


def test_cross_conversation_shared_blobs_survive_other_delete(client, database, settings):
    first, second = room(client), room(client)
    a = upload(client, first).json()
    finish(database, settings)
    b = upload(client, second).json()
    finish(database, settings)
    assert a["id"] != b["id"] and not b["reused"]
    assert remove(client, a).status_code == 200
    assert collect_now(database, settings) == 1
    assert client.get(f"/api/attachments/{b['id']}/versions/1/original").content == b"one\ntwo"
    assert remove(client, b).status_code == 200
    assert collect_now(database, settings) == 1
    assert not (settings.resolved_attachment_dir() / (a["sha256"] + ".blob")).exists()


def test_duplicate_upload_reuses_only_matching_content_format_and_options(client, database):
    source = room(client)
    first = upload(client, source).json()
    duplicate = upload(client, source, key="other-key").json()
    assert duplicate["reused"] and duplicate["version_id"] == first["version_id"]
    assert len(client.get(f"/api/conversations/{source['id']}/attachments").json()) == 1
    different = upload(client, source, key="new-options", options=json.dumps({"ocr": False})).json()
    assert different["version_id"] != first["version_id"]
    different_format = upload(client, source, key="new-format", name="facts.md").json()
    assert different_format["version_id"] != first["version_id"]
    with database.transaction() as session:
        assert session.scalar(select(func.count()).select_from(AttachmentJob)) == 3


def test_deleted_upload_idempotency_cannot_resurrect_entry(client, database, settings):
    source = room(client)
    old = upload(client, source).json()
    assert remove(client, old).status_code == 200
    collect_now(database, settings)
    assert upload(client, source).status_code == 409
    new = upload(client, source, key="fresh-upload").json()
    assert new["id"] != old["id"] and not new["reused"]
    assert client.get(f"/api/attachments/{new['id']}/versions/1/original").content == b"one\ntwo"


def test_late_parser_result_never_publishes_and_collection_waits_for_cleanup(
    client, database, settings
):
    source = room(client)
    value = upload(client, source).json()
    runner = AttachmentJobRunner(database, settings)
    lease = runner.claim()
    assert remove(client, value).status_code == 200
    assert runner.observe(lease) == "cancel_requested"
    runner.finish(lease, status="succeeded", document=document("MUST NOT PUBLISH"))
    assert collect_now(database, settings) == 0
    with database.transaction() as session:
        assert session.get(AttachmentVersion, value["version_id"]).current_representation_id is None
        assert session.get(AttachmentJob, value["job"]["id"]).status == "cancelled"
    runner.release_cleanup(lease)
    assert collect_now(database, settings) == 1


def test_two_deleted_entries_sharing_hash_can_both_complete(client, database, settings):
    source = room(client)
    a = upload(client, source).json()
    b = upload(client, source, key="different-parse", options=json.dumps({"ocr": False})).json()
    assert remove(client, a).status_code == remove(client, b).status_code == 200
    assert collect_now(database, settings) == 2


def test_store_collection_lock_excludes_concurrent_publication(tmp_path):
    acquired = threading.Event()

    def writer():
        with guard(tmp_path):
            acquired.set()

    with guard(tmp_path):
        thread = threading.Thread(target=writer)
        thread.start()
        assert not acquired.wait(0.15)
    thread.join(timeout=3)
    assert acquired.is_set() and not thread.is_alive()


def test_worker_collects_deleted_items_without_starting_model(client, database, settings):
    source = room(client)
    value = upload(client, source).json()
    assert remove(client, value).status_code == 200
    runner = AttachmentJobRunner(database, settings)
    asyncio.run(runner.tick())
    assert not runner.tasks
    assert client.get(f"/api/attachments/{value['id']}/lifecycle").json()["state"] == "deleted"
