"""Optional fixed-image LibreOffice conversion on an explicitly local daemon.

The container has one read-only input mount, no network, and bounded tmpfs.
Converted bytes return through a counted pipe; no host output mount is writable.
"""

import hashlib
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
import zipfile
from pathlib import Path
from uuid import uuid4
from xml.etree import ElementTree

from .docker_support import local_daemon, resolve_docker_cli
from .parsers import MAX_SOURCE, ParserError


def parse_doc(ctx):
    ctx.result["format"] = "doc"
    image = os.environ.get("MAC_ATTACHMENT_DOC_IMAGE", "")
    docker_cli = resolve_docker_cli(os.environ.get("MAC_ATTACHMENT_DOCKER_CLI"))
    if not image or not docker_cli:
        raise ParserError(
            "legacy_doc_converter_unavailable",
            "旧DOC转换需要本机受限LibreOffice容器及固定镜像；当前不可用，未调用宿主Office。",
            unavailable=True,
        )
    if not re.fullmatch(r"(?:[a-z0-9][a-z0-9./:_-]*@)?sha256:[0-9a-f]{64}", image):
        raise ParserError(
            "legacy_doc_image_unpinned",
            "DOC转换镜像必须固定SHA256，不能在运行时拉取。",
            unavailable=True,
        )
    name = os.environ.get("MAC_ATTACHMENT_DOC_CONTAINER_NAME", "mac-doc-" + str(uuid4()))
    if not re.fullmatch(r"mac-doc-[a-z0-9-]{1,80}", name):
        raise ParserError("legacy_doc_container", "DOC转换容器标识无效。", unavailable=True)
    with ctx.path.open("rb") as original:
        signature = original.read(8)
    if not (signature == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" or signature.startswith(b"{\\rtf")):
        raise ParserError("legacy_doc_format", "该DOC不是可转换的Word二进制或RTF文件。")
    with tempfile.TemporaryDirectory(prefix="doc-convert-", dir=ctx.asset_dir.parent) as temporary:
        work = Path(temporary)
        inputs, client_config = work / "input", work / "docker-config"
        inputs.mkdir()
        client_config.mkdir()
        shutil.copyfile(ctx.path, inputs / "source.doc")
        # --mount CSV syntax does not accept unescaped comma-bearing sources.
        if "," in str(inputs):
            raise ParserError("legacy_doc_mount", "转换暂存路径不支持逗号。", unavailable=True)
        prefix = [docker_cli, "--config", str(client_config), "--host", local_daemon()]
        argv = [
            *prefix,
            "run",
            "--rm",
            "--pull",
            "never",
            "--log-driver",
            "none",
            "--name",
            name,
            "--network",
            "none",
            "--read-only",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--user",
            "10001:10001",
            "--pids-limit",
            "64",
            "--memory",
            "768m",
            "--memory-swap",
            "768m",
            "--cpus",
            "1",
            "--ulimit",
            "fsize=67108864:67108864",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=256m,mode=1777",
            "--mount",
            f"type=bind,source={inputs},target=/input,readonly",
            "--env",
            "HOME=/tmp",
            "--env",
            "SAL_USE_VCLPLUGIN=svp",
            "--entrypoint",
            "/usr/bin/timeout",
            image,
            "--signal=KILL",
            "95s",
            "/usr/bin/python3",
            "/opt/mac-convert/convert.py",
        ]
        kwargs = {"creationflags": 0x08000000} if os.name == "nt" else {}
        process = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            **kwargs,
        )
        chunks, stopped = queue.Queue(maxsize=1), threading.Event()

        def pump():
            try:
                while not stopped.is_set():
                    block = process.stdout.read(65536)
                    while not stopped.is_set():
                        try:
                            chunks.put(block, timeout=0.2)
                            break
                        except queue.Full:
                            pass
                    if not block:
                        return
            except (OSError, ValueError):
                return

        reader = threading.Thread(target=pump, daemon=True)
        reader.start()
        converted, size, deadline = work / "converted.docx", 0, time.monotonic() + 105
        try:
            with converted.open("wb") as target:
                while True:
                    if time.monotonic() >= deadline:
                        raise ParserError("legacy_doc_timeout", "DOC受限转换超时，原件仍保留。")
                    try:
                        block = chunks.get(timeout=0.5)
                    except queue.Empty:
                        if process.poll() is not None and not reader.is_alive():
                            raise ParserError(
                                "legacy_doc_conversion_failed", "DOC受限转换未返回文件。"
                            ) from None
                        continue
                    if not block:
                        break
                    size += len(block)
                    if size > MAX_SOURCE:
                        raise ParserError("legacy_doc_output_limit", "DOC转换结果超过50 MiB。")
                    target.write(block)
            with converted.open("rb") as check:
                valid_zip = check.read(2) == b"PK"
            if process.wait(timeout=5) != 0 or size == 0 or not valid_zip:
                raise ParserError(
                    "legacy_doc_conversion_failed", "DOC受限转换失败或未返回有效DOCX。"
                )
            from .parser_archive import validate_container
            from .parser_office import parse_docx

            validate_container(converted, office=True)
            converted_bytes = converted.read_bytes()
            converted_sha256 = hashlib.sha256(converted_bytes).hexdigest()
            converted_asset = ctx.asset(
                converted_bytes,
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                ".docx",
                {"derived": "converted_docx"},
            )
            ctx.result["assets"][-1]["kind"] = "converted_document"
            original_path = ctx.path
            try:
                ctx.path = converted
                parse_docx(ctx)
            finally:
                ctx.path = original_path
                ctx.result["format"] = "doc"
            ctx.segment(
                "converted_document",
                "",
                {"derived": "converted_docx"},
                {"sha256": converted_sha256, "fidelity": "not_verified"},
                [converted_asset],
            )
            ctx.result["parser"]["conversion"] = {
                "engine": "libreoffice-container",
                "image": image,
                "network": "none",
                "source": "original_doc",
                "derived": "docx",
                "fidelity": "not_verified",
                "converted_sha256": converted_sha256,
                "asset_id": converted_asset,
            }
            ctx.result["coverage"]["conversion_fidelity"] = "not_verified"
            # Conversion success does not imply that the native DOCX reader
            # covered footnotes, annotations, math or text inside drawing boxes.
            with zipfile.ZipFile(converted) as archive:
                members = set(archive.namelist())
                for part, label in (
                    ("word/footnotes.xml", "脚注"),
                    ("word/endnotes.xml", "尾注"),
                    ("word/comments.xml", "批注"),
                ):
                    if part in members and any(
                        node.text
                        for node in ElementTree.fromstring(archive.read(part)).iter()
                        if node.tag.rsplit("}", 1)[-1] == "t"
                    ):
                        ctx.warn(
                            "legacy_doc_unread_parts",
                            "转换副本含尚未完整读取的" + label + "，请核对原件。",
                        )
                document = ElementTree.fromstring(archive.read("word/document.xml"))
                if any(
                    node.tag.rsplit("}", 1)[-1] in {"txbxContent", "oMath"}
                    for node in document.iter()
                ):
                    ctx.warn(
                        "legacy_doc_unread_objects",
                        "转换副本含未完整读取的文本框或公式，请核对原件。",
                    )
            ctx.warn(
                "legacy_doc_conversion",
                "内容来自受限转换副本，旧格式版式可能变化；请与原件核对。",
                partial=False,
            )
        finally:
            stopped.set()
            if process.poll() is None:
                process.kill()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            reader.join(timeout=1)
            if not reader.is_alive() and process.stdout:
                process.stdout.close()
            try:
                subprocess.run(
                    [*prefix, "rm", "--force", name],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                    check=False,
                    **kwargs,
                )
            except (OSError, subprocess.TimeoutExpired):
                pass
