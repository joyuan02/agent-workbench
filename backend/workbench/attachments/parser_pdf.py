"""PDFium native text and previews, plus Docling when local models are ready."""

import io
import math
from contextlib import closing

from .parser_image import MAX_PIXELS, checked_model_inventory, local_model, save_preview
from .parsers import MAX_PAGES, ParserError, dependency


def parse_pdf(ctx):
    try:
        try:
            _parse_pdf(ctx)
        except ParserError as exc:
            if not exc.unavailable or ctx.result["segments"] or ctx.result["assets"]:
                raise
            _parse_native_pdf(ctx, exc.code)
    except ParserError:
        raise
    except Exception as exc:
        stage = ctx.result["parser"].get("pdf_stage", "conversion")
        ctx.result["parser"]["failure_type"] = type(exc).__name__
        raise ParserError(
            "pdf_" + stage + "_failed",
            "本地PDF解析失败；请核对PDF和解析依赖，错误阶段及异常类型已记录，原件保持不变。",
        ) from exc


def _check_pages(document):
    page_count = len(document)
    if page_count > MAX_PAGES:
        raise ParserError("page_limit", "PDF超过200页限制，请拆分或选择页范围。")
    for index in range(page_count):
        with closing(document[index]) as page:
            width, height = page.get_size()
            if (
                not math.isfinite(width * height)
                or width <= 0
                or height <= 0
                or math.ceil(width) * math.ceil(height) > MAX_PIXELS
            ):
                raise ParserError("pdf_page_dimensions", "PDF页面尺寸超过安全渲染预算。")
    return page_count


def _parse_native_pdf(ctx, advanced_error):
    parser = ctx.result["parser"]
    parser.update(pdf_stage="native_open", pdf_backend="pypdfium2-native")
    pdfium = dependency("pypdfium2")
    ctx.used("pypdfium2")
    render = ctx.options.get("render", True)
    if render:
        dependency("PIL.Image", "Pillow")
        ctx.used("Pillow")
    with closing(pdfium.PdfDocument(ctx.path)) as document:
        ctx.result["page_count"] = _check_pages(document)
        parser["pdf_stage"] = "native_extract"
        for index in range(ctx.result["page_count"]):
            locator = {"page": index + 1, "area": "full_page"}
            with closing(document[index]) as page:
                with closing(page.get_textpage()) as text_page:
                    text = text_page.get_text_bounded().replace("\r\n", "\n").strip()
                if text:
                    ctx.segment("paragraph", text, locator)
                if render:
                    with closing(page.render(scale=1.0)) as bitmap:
                        with bitmap.to_pil() as image:
                            asset = save_preview(ctx, image.convert("RGB"), locator)
                    ctx.segment(
                        "page_image",
                        "",
                        locator,
                        {"visual_interpretation": "not_performed"},
                        [asset],
                    )
    ctx.result["coverage"].update(
        text="native_only" if ctx.text_bytes else "not_found",
        tables="not_processed",
        images="page_previews" if render else "not_requested",
        visual="not_performed",
    )
    parser["advanced_unavailable"] = advanced_error
    parser.pop("pdf_stage", None)
    text_result = "已读取 PDF 自带文字。" if ctx.text_bytes else "未找到可提取的 PDF 文字。"
    ctx.warn("pdf_native_only", f"{text_result}扫描件 OCR 和表格结构识别需要高级解析环境。")


def _parse_pdf(ctx):
    ctx.result["format"] = "pdf"
    ctx.result["parser"]["pdf_stage"] = "models"
    directory, inventory = checked_model_inventory()
    required = ["pdf_layout", "pdf_table"]
    if ctx.options.get("ocr", True):
        required += ["ocr_det", "ocr_cls", "ocr_rec"]
    for name in required:
        local_model(directory, inventory, name)
    pdfium = dependency("pypdfium2")
    ctx.used("pypdfium2")
    ctx.result["parser"]["pdf_stage"] = "open"
    with closing(pdfium.PdfDocument(ctx.path)) as document:
        page_count = _check_pages(document)
    ctx.result["parser"]["pdf_stage"] = "dependencies"
    options_module = dependency("docling.datamodel.pipeline_options", "docling-slim")
    converter_module = dependency("docling.document_converter", "docling-slim")
    base = dependency("docling.datamodel.base_models", "docling-slim")
    doc_types = dependency("docling_core.types.doc", "docling-core")
    accelerator = dependency("docling.datamodel.accelerator_options", "docling-slim")
    pdf_backend = dependency("docling.backend.pypdfium2_backend", "docling-slim")
    ctx.used("docling-slim")
    ctx.used("docling-core")
    ctx.used("docling-parse")
    artifacts_path = directory / inventory.get("docling_artifacts_path", "docling")
    if not artifacts_path.resolve().is_relative_to(directory) or not artifacts_path.is_dir():
        raise ParserError("models_missing", "Docling本地模型目录未准备。", unavailable=True)
    rapid_options = options_module.RapidOcrOptions(
        backend="onnxruntime",
        lang=["ch"],
        model_size="small",
        mode=options_module.OcrMode.DEFAULT,
        det_model_path=str(local_model(directory, inventory, "ocr_det"))
        if ctx.options.get("ocr")
        else None,
        cls_model_path=str(local_model(directory, inventory, "ocr_cls"))
        if ctx.options.get("ocr")
        else None,
        rec_model_path=str(local_model(directory, inventory, "ocr_rec"))
        if ctx.options.get("ocr")
        else None,
    )
    pipeline_options = options_module.PdfPipelineOptions(
        artifacts_path=artifacts_path,
        accelerator_options=accelerator.AcceleratorOptions(
            device=accelerator.AcceleratorDevice.CPU, num_threads=4
        ),
        ocr_options=rapid_options,
        do_ocr=ctx.options.get("ocr", True),
        do_table_structure=True,
        do_picture_description=False,
        do_picture_classification=False,
        do_code_enrichment=False,
        do_formula_enrichment=False,
        enable_remote_services=False,
        allow_external_plugins=False,
        generate_page_images=ctx.options.get("render", True),
        generate_picture_images=ctx.options.get("render", True),
        images_scale=1.0,
        document_timeout=180.0,
    )
    ctx.result["parser"]["pdf_stage"] = "initialize"
    converter = converter_module.DocumentConverter(
        allowed_formats=[base.InputFormat.PDF],
        format_options={
            base.InputFormat.PDF: converter_module.PdfFormatOption(
                pipeline_options=pipeline_options,
                backend=pdf_backend.PyPdfiumDocumentBackend,
            )
        },
    )
    ctx.result["parser"]["pdf_backend"] = "docling-pypdfium2"
    stream = base.DocumentStream(name=ctx.filename, stream=io.BytesIO(ctx.path.read_bytes()))
    ctx.result["parser"]["pdf_stage"] = "conversion"
    result = converter.convert(stream, max_num_pages=MAX_PAGES, max_file_size=50 * 1024 * 1024)
    ctx.result["parser"]["pdf_stage"] = "normalize"
    doc = result.document
    ctx.result["page_count"] = page_count
    ctx.result["parser"]["models"] = [
        {"purpose": name, "sha256": inventory["models"][name]["sha256"]} for name in required
    ]
    items = doc.iterate_items(
        with_groups=True,
        traverse_pictures=True,
        included_content_layers=set(doc_types.ContentLayer),
    )
    for index, (item, level) in enumerate(items, 1):
        provenance = getattr(item, "prov", [])
        locator = {"node": getattr(item, "self_ref", str(index))}
        if provenance:
            pages = sorted({location.page_no for location in provenance})
            locator.update({"page": pages[0]} if len(pages) == 1 else {"pages": pages})
            locator["provenance"] = [location.model_dump(mode="json") for location in provenance]
            if len(provenance) == 1:
                location = provenance[0]
                locator.update(
                    bbox=location.bbox.model_dump(mode="json"),
                    coord_origin=str(location.bbox.coord_origin),
                )
                if getattr(location, "charspan", None):
                    locator["charspan"] = list(location.charspan)
        label = getattr(item, "label", "text")
        kind = getattr(label, "value", str(label))
        text = getattr(item, "text", "")
        metadata = {
            "level": level,
            "parent": getattr(getattr(item, "parent", None), "cref", None),
            "children": [child.cref for child in getattr(item, "children", [])],
            "content_layer": getattr(getattr(item, "content_layer", None), "value", None),
        }
        if hasattr(item, "data") and hasattr(item.data, "table_cells"):
            metadata["table"] = item.data.model_dump(mode="json")
            text = item.export_to_markdown(doc=doc)
            kind = "table"
        asset_ids = []
        if ctx.options.get("render", True) and getattr(item, "label", "") in ("picture", "table"):
            image = item.get_image(doc)
            if image is not None:
                asset_ids.append(save_preview(ctx, image.convert("RGB"), locator))
        if text or asset_ids or kind == "table" or metadata["children"]:
            ctx.segment(kind, text, locator, metadata, asset_ids)
    if ctx.options.get("render", True):
        for page in doc.pages.values():
            if page.image is not None:
                locator = {"page": page.page_no, "area": "full_page"}
                asset = save_preview(ctx, page.image.pil_image.convert("RGB"), locator)
                ctx.segment(
                    "page_image", "", locator, {"visual_interpretation": "not_performed"}, [asset]
                )
    status = getattr(result.status, "value", str(result.status))
    if status != "success":
        ctx.warn("pdf_partial", "PDF转换仅部分成功；请核对缺页和提取质量。")
    ctx.result["coverage"].update(
        text="native_and_region_ocr" if ctx.options.get("ocr") else "native_only",
        tables="structure_extracted_unverified",
        images="page_and_picture_previews" if ctx.options.get("render") else "not_requested",
        visual="not_performed",
    )
    ctx.result["parser"].pop("pdf_stage", None)
