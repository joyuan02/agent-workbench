"""Bounded bitmap previews and optional local, explicitly pinned RapidOCR."""

import hashlib
import io
import json
from pathlib import Path

from .parsers import ParserError, dependency, model_directory

MAX_PIXELS = 24_000_000
MAX_PREVIEW_BYTES = 10 * 1024 * 1024


class PreviewBudgetExceeded(Exception):
    pass


class PreviewBuffer(io.BytesIO):
    def write(self, content):
        if self.tell() + len(content) > MAX_PREVIEW_BYTES:
            raise PreviewBudgetExceeded
        return super().write(content)


def save_preview(ctx, image, locator):
    """Bound the derivative; OCR retains the EXIF-normalized original bitmap."""
    preview = image
    mime, suffix = "image/png", ".png"
    output = PreviewBuffer()
    try:
        preview.save(output, format="PNG", optimize=False)
    except PreviewBudgetExceeded:
        Image = dependency("PIL.Image", "Pillow")
        mime, suffix = "image/jpeg", ".jpg"
        preview = image.copy()
        preview.thumbnail((3000, 3000), Image.Resampling.LANCZOS)
        while True:
            output = PreviewBuffer()
            try:
                preview.save(output, format="JPEG", quality=85, optimize=False)
                break
            except PreviewBudgetExceeded:
                if min(preview.size) <= 64:
                    raise ParserError(
                        "preview_budget", "无法在10 MiB预算内生成安全预览。"
                    ) from None
                preview = preview.resize(
                    (max(1, int(preview.width * 0.75)), max(1, int(preview.height * 0.75))),
                    Image.Resampling.LANCZOS,
                )
        ctx.warn(
            "preview_reencoded",
            "派生预览已按10 MiB预算转为JPEG；原件和OCR输入未改变。",
            locator,
            partial=False,
        )
    transform = {
        "source_width": image.width,
        "source_height": image.height,
        "width": preview.width,
        "height": preview.height,
        "scale_x": preview.width / image.width,
        "scale_y": preview.height / image.height,
        "source_coordinate_space": "exif_normalized_original_pixels",
        "preview_coordinate_space": "preview_pixels",
    }
    if preview.size != image.size:
        ctx.warn(
            "preview_downscaled",
            "派生预览已缩小；OCR边界框使用规范化原图像素，缩放关系记录在预览元数据中。",
            locator,
            partial=False,
        )
    asset_id = ctx.asset(output.getvalue(), mime, suffix, locator)
    asset = next(asset for asset in ctx.result["assets"] if asset["asset_id"] == asset_id)
    asset["metadata"] = {"preview": transform}
    return asset_id


def normalized_image(ctx, data: bytes, locator: dict):
    Image = dependency("PIL.Image", "Pillow")
    ImageOps = dependency("PIL.ImageOps", "Pillow")
    ctx.used("Pillow")
    try:
        with Image.open(io.BytesIO(data)) as source:
            if source.width * source.height > MAX_PIXELS or source.width < 1 or source.height < 1:
                raise ParserError("image_pixels", "图像像素数量超过24 MP限制。")
            normalized = ImageOps.exif_transpose(source)
            source_mode = normalized.mode
            has_alpha = any(band.upper() == "A" for band in normalized.getbands()) or (
                "transparency" in normalized.info
            )
            if has_alpha:
                rgba = normalized.convert("RGBA")
                background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
                image = Image.alpha_composite(background, rgba).convert("RGB")
                ctx.warn(
                    "image_alpha_composited",
                    "透明背景已合成白底用于预览和OCR；原件未改变。",
                    locator,
                    partial=False,
                )
            else:
                image = normalized.convert("RGB")
            if getattr(source, "n_frames", 1) > 1:
                ctx.warn("image_first_frame", "多帧图像仅生成首帧预览。", locator)
    except ParserError:
        raise
    except Exception as exc:
        raise ParserError("image_decode", "图像损坏或无法安全解码。") from exc
    asset_id = save_preview(ctx, image, locator)
    asset = next(asset for asset in ctx.result["assets"] if asset["asset_id"] == asset_id)
    asset["metadata"]["normalization"] = {
        "source_mode": source_mode,
        "orientation": "exif_transposed",
        "alpha_handling": "white_background_composite" if has_alpha else "not_needed",
        "background": "#FFFFFF" if has_alpha else None,
        "applies_to": ["preview", "ocr"],
    }
    return image, asset_id


def checked_model_inventory():
    directory = model_directory()
    manifest = directory / "manifest.json"
    if not manifest.is_file():
        raise ParserError(
            "models_missing", "本地解析模型清单未准备，未自动下载模型。", unavailable=True
        )
    try:
        inventory = json.loads(manifest.read_text(encoding="utf-8"))
    except (ValueError, OSError) as exc:
        raise ParserError("models_manifest", "本地解析模型清单无效。", unavailable=True) from exc
    for entry in inventory.get("files", []):
        target = (directory / entry.get("path", "")).resolve()
        if not target.is_relative_to(directory) or not target.is_file() or target.is_symlink():
            raise ParserError("models_missing", "本地模型支持文件不完整。", unavailable=True)
        with target.open("rb") as source:
            digest = hashlib.file_digest(source, "sha256").hexdigest()
        if digest != entry.get("sha256"):
            raise ParserError("model_integrity", "本地模型支持文件哈希不匹配。", unavailable=True)
    return directory, inventory


def local_model(directory: Path, inventory: dict, name: str) -> Path:
    entry = inventory.get("models", {}).get(name)
    if not isinstance(entry, dict) or not isinstance(entry.get("sha256"), str):
        raise ParserError("model_unpinned", f"本地模型 {name} 没有固定哈希。", unavailable=True)
    target = (directory / entry.get("path", "")).resolve()
    if not target.is_relative_to(directory) or not target.is_file() or target.is_symlink():
        raise ParserError("models_missing", f"本地模型 {name} 不存在。", unavailable=True)
    with target.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    if digest != entry["sha256"]:
        raise ParserError("model_integrity", f"本地模型 {name} 哈希不匹配。", unavailable=True)
    return target


def ocr_image(ctx, image, locator):
    rapidocr = dependency("rapidocr", "rapidocr")
    numpy = dependency("numpy")
    ctx.used("rapidocr")
    ctx.used("onnxruntime")
    directory, inventory = checked_model_inventory()
    paths = {
        name: local_model(directory, inventory, name) for name in ("ocr_det", "ocr_cls", "ocr_rec")
    }
    for name in paths:
        ctx.result["parser"]["models"].append(
            {"purpose": name, "sha256": inventory["models"][name]["sha256"]}
        )
    params = {
        "Det.model_path": str(paths["ocr_det"]),
        "Cls.model_path": str(paths["ocr_cls"]),
        "Rec.model_path": str(paths["ocr_rec"]),
        "Det.engine_type": rapidocr.EngineType.ONNXRUNTIME,
        "Cls.engine_type": rapidocr.EngineType.ONNXRUNTIME,
        "Rec.engine_type": rapidocr.EngineType.ONNXRUNTIME,
        "EngineConfig.onnxruntime.use_cuda": False,
        "EngineConfig.onnxruntime.use_dml": False,
    }
    engine = rapidocr.RapidOCR(params=params)
    output = engine(numpy.asarray(image))
    for index, text in enumerate(output.txts or ()):
        score = float(output.scores[index]) if output.scores is not None else None
        box = output.boxes[index].tolist() if output.boxes is not None else None
        ctx.segment(
            "ocr_text",
            text,
            {
                **locator,
                "line": index + 1,
                "bbox": box,
                "coord_origin": "top_left",
                "unit": "pixel",
                "coordinate_space": "exif_normalized_original_pixels",
                "image_width": image.width,
                "image_height": image.height,
            },
            {"confidence": score},
        )
    ctx.result["coverage"]["text"] = "ocr_complete"
    ctx.warn(
        "ocr_not_verified", "OCR为机器识别文字，未验证准确性或图片语义。", locator, partial=False
    )


def parse_image(ctx):
    ctx.result["format"] = "image"
    if ctx.path.stat().st_size > 20 * 1024 * 1024:
        raise ParserError("image_size", "图片超过20 MiB限制。")
    locator = {"page": 1}
    image, asset_id = normalized_image(ctx, ctx.path.read_bytes(), locator)
    ctx.segment(
        "image",
        "",
        locator,
        {"width": image.width, "height": image.height, "visual_interpretation": "not_performed"},
        [asset_id],
    )
    ctx.result["page_count"] = 1
    ctx.result["coverage"].update(images="complete", text="not_requested", visual="not_performed")
    if ctx.options.get("ocr", False):
        try:
            ocr_image(ctx, image, locator)
        except ParserError as exc:
            ctx.warn(exc.code, exc.message, locator)
            ctx.result["coverage"]["text"] = "unavailable"
        except Exception:
            ctx.warn(
                "ocr_failed",
                "本地OCR不可用或识别失败；安全预览仍可供获授权的视觉模型使用。",
                locator,
            )
            ctx.result["coverage"]["text"] = "unavailable"
