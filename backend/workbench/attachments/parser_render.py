"""Optional immutable Office page previews; native text survives render errors."""

import hashlib
import io
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from uuid import uuid4

from .docker_support import local_daemon, resolve_docker_cli
from .parsers import ParserError, dependency


def render_office(ctx):
    image = os.environ.get("MAC_ATTACHMENT_OFFICE_IMAGE") or os.environ.get(
        "MAC_ATTACHMENT_DOC_IMAGE", ""
    )
    cli = resolve_docker_cli(os.environ.get("MAC_ATTACHMENT_DOCKER_CLI"))
    try:
        if not cli or not re.fullmatch(r"(?:[a-z0-9][a-z0-9./:_-]*@)?sha256:[0-9a-f]{64}", image):
            raise ParserError(
                "office_preview_unavailable",
                "页面预览需要本机已验证的固定 LibreOffice 镜像；原生文字仍可读取。",
            )
        # The immutable blob store uses .blob paths; conversion follows the validated upload name.
        suffix = Path(ctx.filename).suffix.lower().lstrip(".")
        if suffix not in {"docx", "doc", "pptx", "xlsx"}:
            raise ParserError("office_preview_format", "该文件不支持 Office 页面预览。")
        name = os.environ.get("MAC_ATTACHMENT_DOC_CONTAINER_NAME", "mac-doc-" + str(uuid4()))
        if not re.fullmatch(r"mac-doc-[a-z0-9-]{1,80}", name):
            raise ParserError("office_preview_container", "转换容器标识无效。")
        with tempfile.TemporaryDirectory(prefix="office-pages-", dir=ctx.asset_dir.parent) as temp:
            work = Path(temp)
            inputs = work / "input"
            inputs.mkdir()
            client = work / "docker-config"
            client.mkdir()
            shutil.copyfile(ctx.path, inputs / ("source." + suffix))
            shutil.copyfile(
                Path(__file__).with_name("office_render_worker.py"), inputs / "render.py"
            )
            if "," in str(inputs):
                raise ParserError("office_preview_mount", "转换暂存路径不支持逗号。")
            prefix = [cli, "--config", str(client), "--host", local_daemon()]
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
                "1024m",
                "--memory-swap",
                "1024m",
                "--cpus",
                "1",
                "--ulimit",
                "fsize=67108864:67108864",
                "--tmpfs",
                "/tmp:rw,noexec,nosuid,size=384m,mode=1777",
                "--mount",
                f"type=bind,source={inputs},target=/input,readonly",
                "--entrypoint",
                "/usr/bin/python3",
                image,
                "/input/render.py",
                suffix,
            ]
            flags = {"creationflags": 0x08000000} if os.name == "nt" else {}
            process = subprocess.Popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                **flags,
            )
            chunks = queue.Queue(maxsize=2)
            stop = threading.Event()

            def pump():
                while not stop.is_set():
                    data = process.stdout.read(65536)
                    while not stop.is_set():
                        try:
                            chunks.put(data, timeout=0.2)
                            break
                        except queue.Full:
                            pass
                    if not data:
                        return

            thread = threading.Thread(target=pump, daemon=True)
            thread.start()
            data = bytearray()
            deadline = time.monotonic() + 100
            try:
                while True:
                    if time.monotonic() > deadline:
                        raise ParserError("office_preview_timeout", "页面预览超时，保留原生解析。")
                    try:
                        chunk = chunks.get(timeout=0.3)
                    except queue.Empty:
                        if process.poll() is not None and not thread.is_alive():
                            raise ParserError(
                                "office_preview_failed", "页面转换未返回文件。"
                            ) from None
                        continue
                    if not chunk:
                        break
                    data.extend(chunk)
                    if len(data) > 50 * 1024 * 1024:
                        raise ParserError(
                            "office_preview_limit", "转换 PDF 超过50MiB，未继续渲染。"
                        )
                if process.wait(timeout=5) or not data.startswith(b"%PDF-"):
                    raise ParserError("office_preview_failed", "未生成有效页面预览，保留原生解析。")
            finally:
                stop.set()
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=5)
                thread.join(timeout=1)
                subprocess.run(
                    [*prefix, "rm", "--force", name],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                    check=False,
                    **flags,
                )
            pdfium = dependency("pypdfium2")
            ctx.used("pypdfium2")
            pdf = pdfium.PdfDocument(bytes(data))
            try:
                pages = len(pdf)
                ctx.result["coverage"]["converted_page_count"] = pages
                for index in range(min(pages, 20)):
                    page = pdf[index]
                    bitmap = page.render(scale=1.25)
                    try:
                        image_data = io.BytesIO()
                        bitmap.to_pil().save(image_data, format="PNG")
                        locator = {
                            "page": index + 1,
                            "derived": "converted_office_pdf",
                            "page_basis": "conversion",
                        }
                        if suffix == "pptx":
                            locator["slide"] = index + 1
                        asset = ctx.asset(image_data.getvalue(), "image/png", ".png", locator)
                        ctx.segment(
                            "rendered_page",
                            "",
                            locator,
                            {
                                "text_origin": "none",
                                "page_basis": "conversion",
                                "visual_interpretation": "not_performed",
                            },
                            [asset],
                        )
                    finally:
                        bitmap.close()
                        page.close()
                if pages > 20:
                    ctx.warn(
                        "office_preview_partial",
                        "页面预览仅生成前20页；原生文字的读取范围另行记录。",
                    )
            finally:
                pdf.close()
            ctx.result["parser"]["office_render"] = {
                "engine": "libreoffice-container",
                "image": image,
                "network": "none",
                "converted_pdf_sha256": hashlib.sha256(data).hexdigest(),
                "fidelity": "not_verified",
            }
            ctx.result["coverage"]["rendering"] = "converted_office_pages"
            ctx.warn(
                "office_preview_fidelity",
                "页面来自转换副本，字体和排版可能变化；不能当作原件页码或保真证明。",
                partial=False,
            )
    except (ParserError, OSError, ValueError, subprocess.SubprocessError) as exc:
        ctx.warn(
            getattr(exc, "code", "office_preview_failed"),
            getattr(exc, "message", "页面预览未完成，原生解析与原件仍保留。"),
        )
