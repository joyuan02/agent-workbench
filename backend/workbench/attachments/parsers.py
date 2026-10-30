"""File-only parsers. No application database, credentials or model API calls."""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
from pathlib import Path

VERSION = "1.1.0"
MAX_SOURCE = 50 * 1024 * 1024
MAX_TEXT = 5 * 1024 * 1024
MAX_NODES = 20000
MAX_ASSETS = 256
MAX_ASSET_BYTES = 128 * 1024 * 1024
MAX_PAGES = 200


class ParserError(Exception):
    def __init__(self, code: str, message: str, *, unavailable: bool = False):
        super().__init__(message)
        self.code, self.message, self.unavailable = code, message, unavailable


def dependency(module: str, package: str | None = None):
    try:
        import importlib

        return importlib.import_module(module)
    except (ImportError, OSError) as exc:
        raise ParserError(
            "dependency_unavailable",
            f"解析依赖 {package or module} 未安装或无法加载。",
            unavailable=True,
        ) from exc


class ParseContext:
    def __init__(self, path: Path, filename: str, options: dict):
        self.path, self.filename, self.options = path, filename, options
        self.asset_dir = Path(options.get("_asset_dir", path.parent / "parsed-assets")).resolve()
        self.text_bytes = 0
        self.asset_bytes = 0
        self.result = {
            "schema_version": 1,
            "format": "unknown",
            "page_count": None,
            "segments": [],
            "assets": [],
            "coverage": {
                "text": "not_processed",
                "images": "not_processed",
                "scope": "selected_file",
            },
            "warnings": [],
            "complete": True,
            "status": "ready",
            "parser": {
                "name": "mac-attachments",
                "version": VERSION,
                "dependencies": {},
                "models": [],
            },
        }

    def used(self, package: str):
        try:
            self.result["parser"]["dependencies"][package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            self.result["parser"]["dependencies"][package] = "unavailable"

    def warn(self, code: str, message: str, locator: dict | None = None, *, partial: bool = True):
        warning = {"code": code, "message": message}
        if locator:
            warning["locator"] = locator
        self.result["warnings"].append(warning)
        if partial:
            self.result["complete"] = False
            if self.result["status"] == "ready":
                self.result["status"] = "partial"

    def segment(
        self, kind: str, text: str, locator: dict, metadata: dict | None = None, asset_ids=None
    ):
        if len(self.result["segments"]) >= MAX_NODES:
            raise ParserError("segment_limit", "提取节点数量超过限制，请缩小材料范围。")
        self.text_bytes += len(text.encode("utf-8"))
        if self.text_bytes > MAX_TEXT:
            raise ParserError("extracted_text_limit", "提取正文超过5 MiB，请拆分材料。")
        identity = hashlib.sha256(
            json.dumps([kind, locator, len(self.result["segments"])], sort_keys=True).encode()
        ).hexdigest()[:24]
        value = {"id": identity, "kind": kind, "locator": locator, "text": text}
        if metadata:
            value["metadata"] = metadata
        if asset_ids:
            value["asset_ids"] = list(asset_ids)
        self.result["segments"].append(value)
        return value

    def asset(self, content: bytes, mime: str, suffix: str, locator: dict):
        if (
            len(self.result["assets"]) >= MAX_ASSETS
            or self.asset_bytes + len(content) > MAX_ASSET_BYTES
        ):
            raise ParserError("asset_limit", "派生图像数量或总大小超过限制，请缩小材料范围。")
        digest = hashlib.sha256(content).hexdigest()
        asset_id = "asset-" + digest[:24]
        existing = next(
            (
                a
                for a in self.result["assets"]
                if a["asset_id"] == asset_id and a["locator"] == locator
            ),
            None,
        )
        if existing:
            return asset_id
        # A repeated bitmap can have different provenance; preserve both identities.
        if any(a["asset_id"] == asset_id for a in self.result["assets"]):
            asset_id += "-" + str(len(self.result["assets"]))
        self.asset_dir.mkdir(parents=True, exist_ok=True)
        target = self.asset_dir / (asset_id + suffix)
        target.write_bytes(content)
        self.asset_bytes += len(content)
        self.result["assets"].append(
            {
                "asset_id": asset_id,
                "id": asset_id,
                "path": "assets/" + target.name,
                "mime": mime,
                "media_type": mime,
                "size": len(content),
                "bytes": len(content),
                "sha256": digest,
                "locator": locator,
            }
        )
        return asset_id


def model_directory() -> Path:
    import sys

    return Path(
        os.environ.get("MAC_ATTACHMENT_MODEL_DIR", str(Path(sys.prefix).parent / "models"))
    ).resolve()


def parse_file(path: Path, filename: str, options: dict | None = None) -> dict:
    options = dict(options or {})
    options.setdefault("ocr", True)
    options.setdefault("render", True)
    ctx = ParseContext(Path(path), filename, options)
    try:
        if not ctx.path.is_file() or ctx.path.is_symlink():
            raise ParserError("source_missing", "待解析原件不存在或不是普通文件。")
        if ctx.path.stat().st_size > MAX_SOURCE:
            raise ParserError("source_limit", "原件超过50 MiB解析上限。")
        suffix = Path(filename).suffix.lower()
        text_suffixes = {
            ".txt",
            ".md",
            ".markdown",
            ".csv",
            ".tsv",
            ".json",
            ".jsonl",
            ".xml",
            ".yaml",
            ".yml",
            ".html",
            ".css",
            ".log",
            ".py",
            ".js",
            ".ts",
            ".tsx",
            ".jsx",
            ".sql",
            ".sh",
            ".ps1",
            ".toml",
            ".ini",
            ".cfg",
            ".rst",
        }
        if suffix in text_suffixes:
            from .parser_text import parse_text

            parse_text(ctx)
        elif suffix in {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif"}:
            from .parser_image import parse_image

            parse_image(ctx)
        elif suffix == ".pdf":
            from .parser_pdf import parse_pdf

            parse_pdf(ctx)
        elif suffix in {".docx", ".xlsx", ".pptx"}:
            from .parser_archive import validate_container
            from .parser_office import parse_docx, parse_pptx, parse_xlsx

            validate_container(ctx.path, office=True)
            {".docx": parse_docx, ".xlsx": parse_xlsx, ".pptx": parse_pptx}[suffix](ctx)
            if options.get("office_preview"):
                from .parser_render import render_office

                render_office(ctx)
        elif suffix == ".zip":
            from .parser_archive import parse_zip

            parse_zip(ctx)
        elif suffix == ".doc":
            from .parser_doc import parse_doc

            parse_doc(ctx)
            if ctx.options.get("office_preview"):
                from .parser_render import render_office

                render_office(ctx)
        else:
            raise ParserError(
                "format_unsupported",
                "此格式尚无已启用的解析器，原件仍可保留和下载。",
                unavailable=True,
            )
    except ParserError as exc:
        ctx.result.update(status="unavailable" if exc.unavailable else "failed", complete=False)
        ctx.result["error"] = {"code": exc.code, "message": exc.message}
    except Exception:
        ctx.result.update(status="failed", complete=False)
        ctx.result["error"] = {
            "code": "parse_failed",
            "message": "文件损坏、格式不符或解析失败；原件保持不变。",
        }
    return ctx.result
