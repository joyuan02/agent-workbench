"""Engineering files preserve distinct representations and selected scope."""

from contextlib import contextmanager

import pytest

from workbench.attachments.engineering import input_files
from workbench.errors import DomainError


class Database:
    @contextmanager
    def transaction(self):
        yield None


def reference(representation):
    return {
        "attachment_id": "a" * 36,
        "version_id": "b" * 36,
        "representation_id": representation * 36,
        "selector": {"pages": [1]},
        "frozen": True,
        "name": "source.pdf",
        "format": "pdf",
        "sha256": "hash",
    }


def test_two_representations_cannot_overwrite_engineering_files(monkeypatch, settings):
    def read(_session, _store, ref, **_kwargs):
        return {"text": "text for " + ref["representation_id"], "next_cursor": None}

    monkeypatch.setattr("workbench.attachments.service.read_frozen", read)
    output = input_files(
        Database(), settings, {"frozen_attachment_refs": [reference("c"), reference("d")]}
    )
    paths = [path for path in output if path.endswith("selected.txt")]
    assert len(paths) == 2 and output[paths[0]] != output[paths[1]]
    assert all(path.startswith("inputs/attachments/") for path in output)
    assert all("original" not in path for path in output)


def test_selected_engineering_input_over_gateway_limit_is_explicitly_rejected(
    monkeypatch, settings
):
    monkeypatch.setattr(
        "workbench.attachments.service.read_frozen",
        lambda *_a, **_k: {
            "text": "large" * 300000,
            "next_cursor": None,
        },
    )
    with pytest.raises(DomainError) as caught:
        input_files(Database(), settings, {"frozen_attachment_refs": [reference("c")]})
    assert caught.value.code == "executor_attachment_limit"
