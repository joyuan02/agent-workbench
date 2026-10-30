"""Docker discovery is local, controlled by service settings, and never runs Docker."""

import os

import pytest
from pydantic import ValidationError

from workbench.attachments.docker_support import local_daemon, resolve_docker_cli
from workbench.attachments.schemas import ParseOptions


def executable(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    path.chmod(0o700)
    return path


def test_explicit_cli_is_absolute_and_invalid_settings_do_not_fall_back(monkeypatch, tmp_path):
    cli = executable(tmp_path / ("docker.exe" if os.name == "nt" else "docker"))
    monkeypatch.setattr("shutil.which", lambda _name: str(cli))
    assert resolve_docker_cli(cli) == str(cli.resolve())
    assert resolve_docker_cli() == str(cli.resolve())
    assert resolve_docker_cli("") is None
    assert resolve_docker_cli("docker") is None
    assert resolve_docker_cli(tmp_path / "missing" / cli.name) is None
    assert resolve_docker_cli(executable(tmp_path / "other.exe")) is None
    assert resolve_docker_cli(r"\\server\share\docker.exe") is None


@pytest.mark.skipif(os.name != "nt", reason="Windows Desktop installation locations")
@pytest.mark.parametrize("installation", ["per-user", "all-users", "profile-fallback"])
def test_desktop_discovery_works_with_path_from_before_installation(
    monkeypatch, tmp_path, installation
):
    local = tmp_path / "User" / "AppData" / "Local"
    program_files = tmp_path / "Program Files"
    monkeypatch.setattr("shutil.which", lambda _name: None)
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "User"))
    monkeypatch.setenv("ProgramFiles", str(program_files))
    if installation == "all-users":
        cli = executable(program_files / "Docker/Docker/resources/bin/docker.exe")
    else:
        cli = executable(local / "Programs/DockerDesktop/resources/bin/docker.exe")
        if installation == "profile-fallback":
            monkeypatch.delenv("LOCALAPPDATA")
    assert resolve_docker_cli() == str(cli.resolve())


@pytest.mark.parametrize("field", ["docker_cli", "attachment_docker_cli", "docker_host"])
def test_upload_parse_options_cannot_select_executable_or_daemon(field):
    with pytest.raises(ValidationError):
        ParseOptions.model_validate({field: "untrusted"})


def test_daemon_remains_explicitly_local_ignoring_context_environment(monkeypatch):
    monkeypatch.setenv("DOCKER_HOST", "tcp://untrusted.invalid:2375")
    monkeypatch.setenv("DOCKER_CONTEXT", "untrusted")
    assert local_daemon() == (
        "npipe:////./pipe/docker_engine" if os.name == "nt" else "unix:///var/run/docker.sock"
    )
