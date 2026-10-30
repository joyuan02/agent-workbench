"""Trusted local Docker discovery; never accepts executable paths from uploads."""

import os
import shutil
from pathlib import Path


def local_daemon():
    return "npipe:////./pipe/docker_engine" if os.name == "nt" else "unix:///var/run/docker.sock"


def _local_executable(value):
    if not value:
        return None
    candidate = Path(value)
    expected_name = "docker.exe" if os.name == "nt" else "docker"
    if (
        not candidate.is_absolute()
        or str(candidate).startswith(("\\\\", "//"))
        or candidate.name.casefold() != expected_name
    ):
        return None
    try:
        if candidate.is_file() and (os.name == "nt" or os.access(candidate, os.X_OK)):
            resolved = candidate.resolve()
            if not str(resolved).startswith(("\\\\", "//")):
                return str(resolved)
    except OSError:
        pass
    return None


def resolve_docker_cli(configured=None):
    """Resolve once in the worker, then pass that absolute path to the parser.

    An explicit invalid setting fails closed instead of silently selecting some
    other executable. Known Desktop locations cover an already-running worker
    whose PATH predates installation. Nothing changes the user's PATH or context.
    """
    if configured is not None:
        return _local_executable(configured)
    candidates = [shutil.which("docker")]
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA")
        if not local and os.environ.get("USERPROFILE"):
            local = str(Path(os.environ["USERPROFILE"]) / "AppData" / "Local")
        if local:
            candidates.append(Path(local) / "Programs/DockerDesktop/resources/bin/docker.exe")
        program_files = os.environ.get("ProgramFiles")
        if program_files:
            candidates.append(Path(program_files) / "Docker/Docker/resources/bin/docker.exe")
    for candidate in candidates:
        found = _local_executable(candidate)
        if found:
            return found
    return None
