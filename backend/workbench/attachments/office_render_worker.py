"""Runs only inside the read-only, network-disabled conversion container."""

import subprocess
import sys
from pathlib import Path

source = Path("/input") / ("source." + sys.argv[1])
output = Path("/tmp/pages")
output.mkdir()
result = subprocess.run(
    [
        "/usr/bin/libreoffice",
        "-env:UserInstallation=file:///tmp/office-profile",
        "--headless",
        "--convert-to",
        "pdf",
        "--outdir",
        str(output),
        str(source),
    ],
    stdin=subprocess.DEVNULL,
    stdout=subprocess.DEVNULL,
    stderr=subprocess.DEVNULL,
    timeout=85,
    check=False,
    env={"HOME": "/tmp", "PATH": "/usr/bin:/bin", "SAL_USE_VCLPLUGIN": "svp"},
)
pdf = output / "source.pdf"
if result.returncode or not pdf.is_file() or not 0 < pdf.stat().st_size <= 50 * 1024 * 1024:
    raise SystemExit(2)
with pdf.open("rb") as stream:
    while chunk := stream.read(65536):
        sys.stdout.buffer.write(chunk)
