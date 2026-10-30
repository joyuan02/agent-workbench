"""Each production entry point must import in a fresh interpreter, in any order."""

import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize(
    "module",
    [
        "workbench.worker",
        "workbench.main",
        "workbench.resources.agent_driver",
        "workbench.sandbox_gateway.main",
    ],
)
def test_cold_import_has_no_registration_cycles(module):
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run(
        [sys.executable, "-c", "import importlib; importlib.import_module(" + repr(module) + ")"],
        cwd=root,
        env={**os.environ, "PYTHONPATH": str(root / "backend")},
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr
