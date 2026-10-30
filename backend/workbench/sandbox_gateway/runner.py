"""Namespace-only supervisor. The host receives bounded data, never writable mounts."""

import base64
import ctypes
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
from pathlib import Path


def main():
    request = json.load(sys.stdin)
    ctypes.CDLL(None).prctl(4, 0, 0, 0, 0)  # PR_SET_DUMPABLE = 0
    root = Path("/workspace")
    for source in Path("/input").rglob("*"):
        if (
            os.environ.get("WORKBENCH_READONLY_INPUTS") == "1"
            and source.relative_to("/input").parts[0] == "inputs"
        ):
            continue
        if source.is_file() and not source.is_symlink():
            target = root / source.relative_to("/input")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
    process = subprocess.Popen(
        request["argv"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    outputs = {"stdout": bytearray(), "stderr": bytearray()}
    exceeded = threading.Event()

    def read(stream, key):
        while value := stream.read(4096):
            if len(outputs[key]) + len(value) > 400000:
                exceeded.set()
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                return
            outputs[key].extend(value)

    threads = [
        threading.Thread(target=read, args=(stream, key), daemon=True)
        for stream, key in ((process.stdout, "stdout"), (process.stderr, "stderr"))
    ]
    for thread in threads:
        thread.start()
    try:
        process.stdin.write(request.get("stdin", "").encode())
        process.stdin.close()
    except BrokenPipeError:
        pass
    try:
        process.wait(timeout=min(600, max(1, int(request.get("timeout", 600)))))
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()
    for thread in threads:
        thread.join(2)
    files, excluded = [], []
    size = 0
    for path in root.rglob("*"):
        if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(root):
            continue
        if (
            os.environ.get("WORKBENCH_READONLY_INPUTS") == "1"
            and path.relative_to(root).parts[0] == "inputs"
        ):
            continue
        relative = str(path.relative_to(root))
        if any(
            p in ("node_modules", ".git", ".venv", "__pycache__")
            for p in path.relative_to(root).parts
        ):
            continue
        if (
            path.stat().st_size > 1024 * 1024
            or len(files) >= 500
            or size + path.stat().st_size > 8 * 1024 * 1024
        ):
            excluded.append(relative)
            continue
        data = path.read_bytes()
        size += len(data)
        files.append({"path": relative, "data": base64.b64encode(data).decode()})
    print(
        json.dumps(
            {
                "exit_code": process.returncode,
                "output_limit": exceeded.is_set(),
                **{k: bytes(v).decode("utf-8", "replace") for k, v in outputs.items()},
                "files": files,
                "excluded_files": excluded[:100],
                "file_export_complete": not excluded,
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
