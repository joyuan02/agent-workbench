"""Subprocess JSON file protocol. Never initializes MAC services or a business DB."""

import argparse
import json
import os
import socket
from pathlib import Path


def deny_network():
    state = {"policy": "disabled", "blocked_attempts": 0}

    def blocked(*_args, **_kwargs):
        state["blocked_attempts"] += 1
        raise OSError("Attachment parser network access is disabled")

    socket.create_connection = blocked
    socket.socket.connect = blocked
    socket.socket.connect_ex = blocked
    socket.getaddrinfo = blocked
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    os.environ["DO_NOT_TRACK"] = "1"
    os.environ["OTEL_SDK_DISABLED"] = "true"
    return state


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--filename", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--options-json", default="{}")
    args = parser.parse_args()
    output = Path(args.output).resolve()
    options = json.loads(args.options_json)
    allowed = {"zip_members", "ocr", "render", "encoding", "office_preview"}
    if not isinstance(options, dict) or set(options) - allowed:
        raise SystemExit("Unsupported parser options")
    for field in ("ocr", "render", "office_preview"):
        if field in options and type(options[field]) is not bool:
            raise SystemExit("Invalid parser boolean")
    output.parent.mkdir(parents=True, exist_ok=True)
    # Docling imports Path.home() even with explicit artifacts_path. Use a job-local
    # synthetic home rather than inheriting the user's home or token/cache files.
    runtime_home = output.parent / "runtime-home"
    runtime_home.mkdir(exist_ok=True)
    os.environ["USERPROFILE"] = str(runtime_home)
    os.environ["HOME"] = str(runtime_home)
    os.environ["HF_HOME"] = str(runtime_home / "huggingface")
    os.environ["HF_HUB_DISABLE_IMPLICIT_TOKEN"] = "1"
    os.environ["HF_TOKEN_PATH"] = str(runtime_home / "disabled-token")
    options["_asset_dir"] = output.parent / "assets"
    network = deny_network()
    from .parsers import parse_file

    result = parse_file(Path(args.input), args.filename, options)
    result["parser"]["network"] = network
    temporary = output.with_suffix(output.suffix + ".pending")
    temporary.write_text(json.dumps(result, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    temporary.replace(output)
    return 2 if result["status"] in {"failed", "unavailable"} else 0


if __name__ == "__main__":
    raise SystemExit(main())
