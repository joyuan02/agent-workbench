"""Native OOXML extraction: no Office execution, macros or formula evaluation."""

import io
import json
from datetime import date, datetime, time

from .parser_image import normalized_image
from .parsers import MAX_PAGES, ParserError, dependency


def scalar(value):
    if isinstance(value, (date, datetime, time)):
        return value.isoformat()
    if isinstance(value, (str, int, float, bool)) or value is None:
        if isinstance(value, float) and not __import__("math").isfinite(value):
            return str(value)
        return value
    return str(value)


def picture(ctx, data, locator):
    try:
        image, asset_id = normalized_image(ctx, data, locator)
        ctx.segment(
            "image",
            "",
            locator,
            {
                "width": image.width,
                "height": image.height,
                "visual_interpretation": "not_performed",
            },
            [asset_id],
        )
        if ctx.options.get("ocr"):
            from .parser_image import ocr_image

            try:
                ocr_image(ctx, image, locator)
            except Exception:
                ctx.warn("embedded_ocr_unavailable", "内嵌图片OCR未完成；保留安全预览。", locator)
    except ParserError as exc:
        ctx.warn(exc.code, exc.message, locator)


def parse_docx(ctx):
    docx = dependency("docx", "python-docx")
    ctx.used("python-docx")
    ctx.result["format"] = "docx"
    document = docx.Document(ctx.path)
    from docx.opc.constants import RELATIONSHIP_TYPE
    from docx.oxml.ns import qn
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    def images(element, part, locator):
        for image_no, blip in enumerate(element.xpath(".//a:blip"), 1):
            if blip.get(qn("r:link")):
                ctx.warn("external_image_not_fetched", "外部链接图片未联网读取。", locator)
            image = part.related_parts.get(blip.get(qn("r:embed")))
            if image is not None:
                picture(ctx, image.blob, {**locator, "image": image_no})

    def blocks(elements, parent, part, origin, depth=0):
        if depth > 12:
            ctx.warn("docx_table_depth", "嵌套表格超过12层，后续内容未读取。", origin)
            return
        table_no = 0
        for block_no, element in enumerate(elements, 1):
            locator = {**origin, "block": block_no}
            if element.tag == qn("w:p"):
                paragraph = Paragraph(element, parent)
                style = paragraph.style.name if paragraph.style else ""
                ctx.segment(
                    "heading" if style.lower().startswith("heading") else "paragraph",
                    paragraph.text,
                    locator,
                    {"style": style, "text_origin": "native"},
                )
                images(element, part, locator)
            elif element.tag == qn("w:tbl"):
                table_no += 1
                table = Table(element, parent)
                table_path = str(origin.get("table_path", ""))
                table_path = (table_path + "/" if table_path else "") + str(table_no)
                seen = set()
                for row_no, row in enumerate(table.rows, 1):
                    for column_no, cell in enumerate(row.cells, 1):
                        if cell._tc in seen:
                            continue
                        seen.add(cell._tc)
                        cell_locator = {
                            **locator,
                            "table": table_no,
                            "table_path": table_path,
                            "row": row_no,
                            "column": column_no,
                        }
                        ctx.segment(
                            "table_cell",
                            cell.text,
                            cell_locator,
                            {
                                "grid_span": cell._tc.grid_span,
                                "text_origin": "native",
                                "nested_depth": depth,
                            },
                        )
                        images(cell._tc, part, cell_locator)
                        nested = [e for e in cell._tc if e.tag == qn("w:tbl")]
                        if nested:
                            blocks(nested, cell, part, cell_locator, depth + 1)
            if element.xpath(".//w:object"):
                ctx.warn("embedded_object_not_read", "内嵌对象未执行或解析。", locator)

    blocks(document.element.body, document, document.part, {})
    seen_parts = set()
    for relation in document.part.rels.values():
        area = {RELATIONSHIP_TYPE.HEADER: "header", RELATIONSHIP_TYPE.FOOTER: "footer"}.get(
            relation.reltype
        )
        if area and not relation.is_external and relation.target_part.partname not in seen_parts:
            part = relation.target_part
            seen_parts.add(part.partname)
            blocks(part.element, part, part, {"area": area, "part": str(part.partname)})
    with __import__("zipfile").ZipFile(ctx.path) as archive:
        members = set(archive.namelist())
        for path, label in [
            ("word/footnotes.xml", "脚注"),
            ("word/endnotes.xml", "尾注"),
            ("word/comments.xml", "批注"),
        ]:
            if path in members:
                ctx.warn(
                    "docx_unread_related_parts",
                    label + "尚未完整提取，请核对原件。",
                    {"part": path},
                )
    if document.element.xpath(".//w:ins|.//w:del"):
        ctx.warn(
            "tracked_changes", "文档含修订标记；未完整提取修订内容，提取未构成接受或拒绝修订。"
        )
    if document.element.xpath(".//w:txbxContent|.//m:oMath"):
        ctx.warn("docx_unread_objects", "文本框或公式尚未完整提取，请核对原件。")
    ctx.result["coverage"].update(
        text="native_body_nested_tables_headers_footers",
        images="embedded_previews",
        pagination="logical_blocks_not_rendered_pages",
        formulas="not_evaluated",
        annotations="unread_parts_reported",
        revisions="not_accepted_or_rejected",
    )


def parse_xlsx(ctx):
    openpyxl = dependency("openpyxl")
    ctx.used("openpyxl")
    ctx.result["format"] = "xlsx"
    data = ctx.path.read_bytes()
    formulas = openpyxl.load_workbook(io.BytesIO(data), data_only=False, keep_links=False)
    cached = openpyxl.load_workbook(
        io.BytesIO(data), data_only=True, read_only=True, keep_links=False
    )
    try:
        if len(formulas.worksheets) > 100:
            raise ParserError("sheet_limit", "工作表超过100个。")
        for sheet in formulas.worksheets:
            if sheet.max_row * sheet.max_column > 1_000_000:
                raise ParserError("cell_limit", "工作表范围超过100万个单元格，请拆分材料。")
            ranges = list(sheet.merged_cells.ranges)
            cache_rows = cached[sheet.title].iter_rows()
            for row, cache_row in zip(sheet.iter_rows(), cache_rows, strict=True):
                for cell, cache_cell in zip(row, cache_row, strict=True):
                    if cell.value is None:
                        continue
                    formula = cell.value if cell.data_type == "f" else None
                    value = cache_cell.value if formula else cell.value
                    metadata = {
                        "value": scalar(cell.value),
                        "formula": formula,
                        "cached_value": scalar(value),
                        "number_format": cell.number_format,
                        "data_type": cell.data_type,
                        "style_id": cell.style_id,
                        "bold": bool(cell.font.bold),
                        "italic": bool(cell.font.italic),
                        "alignment": cell.alignment.horizontal,
                        "comment": cell.comment.text if cell.comment else None,
                        "sheet_state": sheet.sheet_state,
                        "row_hidden": bool(sheet.row_dimensions[cell.row].hidden),
                        "column_hidden": bool(sheet.column_dimensions[cell.column_letter].hidden),
                        "merged_range": next(
                            (str(span) for span in ranges if cell.coordinate in span), None
                        ),
                    }
                    text = str(cell.value) if formula else str(scalar(cell.value))
                    if formula:
                        text += "\n缓存值：" + (
                            str(scalar(value)) if value is not None else "未报告"
                        )
                    ctx.segment(
                        "cell",
                        text,
                        {
                            "sheet": sheet.title,
                            "cell": cell.coordinate,
                            "row": cell.row,
                            "column": cell.column,
                        },
                        metadata,
                    )
            for index, image in enumerate(sheet._images, 1):
                anchor = getattr(image, "anchor", None)
                origin = getattr(anchor, "_from", None)
                locator = {"sheet": sheet.title, "image": index}
                if origin is not None:
                    locator["cell"] = openpyxl.utils.get_column_letter(origin.col + 1) + str(
                        origin.row + 1
                    )
                    locator["row"], locator["column"] = origin.row + 1, origin.col + 1
                picture(ctx, image._data(), locator)
            if sheet._charts:
                ctx.warn(
                    "spreadsheet_charts_not_interpreted",
                    "表格图表未渲染或视觉解释；保留原件。",
                    {"sheet": sheet.title},
                )
        ctx.warn(
            "formulas_not_calculated",
            "未计算公式；缓存值仅反映原件已保存结果，可能缺失或过期。",
            partial=False,
        )
        ctx.result["coverage"].update(
            text="native_nonempty_cells",
            formulas="formula_and_stored_cache",
            formatting="number_format_and_style_metadata",
            merged_cells="preserved",
            images="embedded_previews",
        )
    finally:
        formulas.close()
        cached.close()


def parse_pptx(ctx):
    pptx = dependency("pptx", "python-pptx")
    ctx.used("python-pptx")
    ctx.result["format"] = "pptx"
    presentation = pptx.Presentation(ctx.path)
    if len(presentation.slides) > MAX_PAGES:
        raise ParserError("slide_limit", "演示文稿超过200页。")
    ctx.result["page_count"] = len(presentation.slides)

    def shapes(items, slide_no, prefix=""):
        for index, shape in enumerate(items, 1):
            locator = {"slide": slide_no, "shape": prefix + str(index), "shape_id": shape.shape_id}
            geometry = {
                "left": int(shape.left),
                "top": int(shape.top),
                "width": int(shape.width),
                "height": int(shape.height),
                "unit": "EMU",
                "name": shape.name,
            }
            if hasattr(shape, "shapes"):
                shapes(shape.shapes, slide_no, prefix + str(index) + ".")
            if getattr(shape, "has_text_frame", False):
                ctx.segment("slide_text", shape.text_frame.text, locator, geometry)
            if getattr(shape, "has_table", False):
                for row_no, row in enumerate(shape.table.rows, 1):
                    for column_no, cell in enumerate(row.cells, 1):
                        if cell.is_spanned:
                            continue
                        ctx.segment(
                            "table_cell",
                            cell.text,
                            {**locator, "row": row_no, "column": column_no},
                            {"row_span": cell.span_height, "column_span": cell.span_width},
                        )
            if getattr(shape, "has_chart", False):
                chart = shape.chart
                series = []
                for entry in chart.series:
                    values = [scalar(value) for value in entry.values]
                    if len(values) > 20000:
                        raise ParserError("chart_limit", "图表数据点超过限制。")
                    series.append({"name": entry.name, "values": values})
                categories = []
                if chart.plots:
                    try:
                        categories = [str(item.label) for item in chart.plots[0].categories]
                    except (AttributeError, ValueError):
                        pass
                ctx.segment(
                    "chart",
                    json.dumps({"categories": categories, "series": series}, ensure_ascii=False),
                    locator,
                    {
                        **geometry,
                        "chart_type": str(chart.chart_type),
                        "visual_interpretation": "not_performed",
                    },
                )
            if hasattr(shape, "image"):
                picture(ctx, shape.image.blob, locator)
            if getattr(shape, "shape_type", None) in (7, 12, 16):
                ctx.warn(
                    "slide_embedded_media_not_read", "幻灯片内嵌媒体或对象未执行/播放。", locator
                )

    for slide_no, slide in enumerate(presentation.slides, 1):
        shapes(slide.shapes, slide_no)
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
            ctx.segment(
                "slide_notes",
                slide.notes_slide.notes_text_frame.text,
                {"slide": slide_no, "area": "notes"},
            )
    ctx.result["coverage"].update(
        text="native_shapes_tables_charts_notes",
        images="embedded_previews",
        rendering="not_rendered_slides",
        visual="not_performed",
    )
