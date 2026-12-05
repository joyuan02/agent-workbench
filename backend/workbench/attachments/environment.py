"""Cached local readiness diagnostics; no document processing or model requests."""

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from workbench.config import PROJECT_ROOT

from .docker_support import local_daemon, resolve_docker_cli

_lock = threading.Lock()
_cache = {}


def inspect_environment(settings, *, refresh=False):
    key = (
        str(settings.attachment_parser_python),
        str(settings.attachment_model_dir),
        str(settings.attachment_docker_cli),
        settings.attachment_doc_image,
    )
    with _lock:
        cached = _cache.get(key)
        if cached and time.monotonic() - cached[0] < (5 if refresh else 60):
            return cached[1]
        kwargs = {"creationflags": 0x08000000} if os.name == "nt" else {}
        environment = {
            key: value
            for key, value in os.environ.items()
            if key.upper() in {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH", "COMSPEC", "PATHEXT"}
        }
        flags = {"office": False, "pdf": False, "pdf_native": False, "ocr": False}
        try:
            result = subprocess.run(
                [
                    str(settings.attachment_parser_python or sys.executable),
                    "-I",
                    str(Path(__file__).with_name("environment_probe.py")),
                    str(settings.attachment_model_dir or ""),
                    str(PROJECT_ROOT / "docs/attachment-parser/models.lock.json"),
                ],
                env=environment,
                capture_output=True,
                timeout=20,
                check=False,
                **kwargs,
            )
            if result.returncode == 0 and len(result.stdout) < 4096:
                data = json.loads(result.stdout)
                flags = {name: data.get(name) is True for name in flags}
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
        doc = False
        cli = resolve_docker_cli(settings.attachment_docker_cli)
        if cli and settings.attachment_doc_image:
            try:
                with tempfile.TemporaryDirectory(prefix="mac-docker-health-") as config:
                    result = subprocess.run(
                        [
                            cli,
                            "--config",
                            config,
                            "--host",
                            local_daemon(),
                            "image",
                            "inspect",
                            settings.attachment_doc_image,
                            "--format",
                            "{{.Os}}",
                        ],
                        env=environment,
                        capture_output=True,
                        timeout=4,
                        check=False,
                        **kwargs,
                    )
                    doc = result.returncode == 0 and result.stdout.strip() == b"linux"
            except (OSError, subprocess.TimeoutExpired):
                pass
        rows = [
            {"id": "text", "label": "文本与 ZIP 目录", "ready": True, "message": "本机基础解析可用"}
        ]
        for name, label in (
            ("office", "DOCX / XLSX / PPTX"),
            ("ocr", "图片文字识别"),
        ):
            rows.append(
                {
                    "id": name,
                    "label": label,
                    "ready": flags[name],
                    "message": "本机依赖及所需离线模型已检查"
                    if flags[name]
                    else "独立解析依赖或离线模型未就绪，请检查本机解析环境",
                }
            )
        pdf_native_only = flags["pdf_native"] and not flags["pdf"]
        rows.append(
            {
                "id": "pdf",
                "label": "PDF 文字与预览" if pdf_native_only else "PDF / 扫描页",
                "ready": flags["pdf"] or pdf_native_only,
                "message": (
                    "扫描件 OCR 和表格结构识别需要高级解析环境"
                    if pdf_native_only
                    else "本机依赖及所需离线模型已检查"
                    if flags["pdf"]
                    else "独立解析依赖或离线模型未就绪，请检查本机解析环境"
                ),
            }
        )
        rows.append(
            {
                "id": "doc",
                "label": "旧 DOC 转换",
                "ready": doc,
                "message": "本机 Linux 引擎及固定镜像可用"
                if doc
                else "请打开 Docker Desktop 并等待 Engine running，或检查固定转换镜像",
            }
        )
        report = {
            "checked_at": time.time(),
            "checks": rows,
            "scope": "local_dependencies_and_model_integrity",
            "note": "环境检查不调用对话模型；具体文件的解析状态另行显示。",
        }
        _cache[key] = time.monotonic(), report
        return report
