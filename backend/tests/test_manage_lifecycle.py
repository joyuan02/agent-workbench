"""Service operations stop only verified owners and wait before discarding state."""

import importlib.util
import json
import os
from pathlib import Path

import pytest


@pytest.fixture
def manage(tmp_path, monkeypatch):
    path = Path(__file__).resolve().parents[2] / "scripts/manage.py"
    spec = importlib.util.spec_from_file_location("lifecycle_manage", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "PID_FILE", tmp_path / "processes.json")
    monkeypatch.setattr(module, "RUNTIME", tmp_path)
    return module


def test_start_refuses_healthy_old_protocol(manage, monkeypatch):
    monkeypatch.setattr(manage, "port_in_use", lambda _: True)
    monkeypatch.setattr(
        manage, "health", lambda: {"status": "ok", "execution_protocol": 3, "active_workers": 1}
    )
    with pytest.raises(RuntimeError, match="restart"):
        manage.start()


@pytest.mark.skipif(os.name != "nt", reason="Windows service-tree semantics")
def test_stop_terminates_verified_trees_worker_first_and_waits(manage, monkeypatch):
    manage.PID_FILE.write_text(json.dumps({"project": str(manage.ROOT), "api": 10, "worker": 20}))
    services = [
        {"pid": 10, "parent": 1, "role": "api"},
        {"pid": 11, "parent": 10, "role": "api"},
        {"pid": 20, "parent": 1, "role": "worker"},
    ]
    snapshots = iter([services, []])
    monkeypatch.setattr(manage, "discover_services", lambda: next(snapshots))
    monkeypatch.setattr(manage, "owned_command", lambda *_args: True)
    monkeypatch.setattr(manage, "port_in_use", lambda _: False)
    calls = []
    monkeypatch.setattr(manage.subprocess, "run", lambda argv, **kwargs: calls.append(argv))
    manage.stop()
    assert calls == [
        ["taskkill.exe", "/PID", "20", "/T", "/F"],
        ["taskkill.exe", "/PID", "10", "/T", "/F"],
    ]
    assert not manage.PID_FILE.exists()


def test_stop_keeps_record_when_port_remains(manage, monkeypatch):
    manage.PID_FILE.write_text(json.dumps({"project": str(manage.ROOT)}))
    monkeypatch.setattr(manage, "discover_services", lambda: [])
    monkeypatch.setattr(manage, "port_in_use", lambda _: True)
    ticks = iter([0, 100])
    monkeypatch.setattr(manage.time, "monotonic", lambda: next(ticks))
    with pytest.raises(RuntimeError, match="retained"):
        manage.stop()
    assert manage.PID_FILE.exists()


def test_stop_rejects_another_workspace_record(manage):
    manage.PID_FILE.write_text(json.dumps({"project": str(manage.ROOT.parent)}))
    with pytest.raises(RuntimeError, match="another workspace"):
        manage.stop()


@pytest.mark.skipif(os.name != "nt", reason="Windows service discovery")
def test_discovery_excludes_unrecorded_test_workers(manage, monkeypatch):
    from types import SimpleNamespace

    manage.PID_FILE.write_text(json.dumps({"project": str(manage.ROOT), "api": 10, "worker": 20}))
    processes = [
        {"pid": 10, "parent": 1, "role": "api", "port8000": True},
        {"pid": 20, "parent": 1, "role": "worker"},
        {"pid": 21, "parent": 20, "role": "worker"},
        {"pid": 30, "parent": 2, "role": "worker"},
    ]
    monkeypatch.setattr(
        manage.subprocess, "run", lambda *_a, **_k: SimpleNamespace(stdout=json.dumps(processes))
    )
    assert {item["pid"] for item in manage.discover_services()} == {10, 20, 21}
