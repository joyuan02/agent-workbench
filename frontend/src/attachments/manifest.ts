import {
  isRecord,
  stringWarnings,
  type AttachmentManifest,
  type AttachmentContent,
  type AttachmentSegment,
  type AttachmentAsset,
  type AttachmentRef,
} from "./types";

export function assertProjection(value: unknown, reference: AttachmentRef) {
  if (
    !isRecord(value) ||
    value.attachment_id !== reference.attachment_id ||
    value.version_id !== reference.version_id ||
    value.representation_id !== reference.representation_id
  )
    throw new Error("附件表示来源不匹配，请重新选择明确版本");
}

function segments(value: unknown): AttachmentSegment[] {
  if (!Array.isArray(value)) throw new Error("附件片段目录格式无效");
  return value.map((item) => {
    if (
      !isRecord(item) ||
      typeof item.id !== "string" ||
      typeof item.kind !== "string" ||
      !isRecord(item.locator)
    )
      throw new Error("附件片段来源格式无效");
    return {
      id: item.id,
      kind: item.kind,
      locator: item.locator,
      text: typeof item.text === "string" ? item.text : "",
      text_length:
        typeof item.text_length === "number" ? item.text_length : undefined,
      label: typeof item.label === "string" ? item.label : undefined,
    };
  });
}

export function parseManifest(value: unknown): AttachmentManifest {
  if (!isRecord(value)) throw new Error("附件目录格式无效");
  const assets: AttachmentAsset[] = Array.isArray(value.assets)
    ? value.assets.flatMap((item) =>
        isRecord(item) &&
        typeof item.id === "string" &&
        typeof item.mime === "string" &&
        typeof item.size === "number" &&
        typeof item.sha256 === "string"
          ? [
              {
                id: item.id,
                mime: item.mime,
                size: item.size,
                sha256: item.sha256,
              },
            ]
          : [],
      )
    : [];
  const members = Array.isArray(value.archive_members)
    ? value.archive_members
    : [];
  return {
    complete: typeof value.complete === "boolean" ? value.complete : undefined,
    status: typeof value.status === "string" ? value.status : undefined,
    page_count:
      typeof value.page_count === "number" &&
      Number.isSafeInteger(value.page_count) &&
      value.page_count > 0
        ? value.page_count
        : null,
    segments: segments(value.segments),
    assets,
    coverage: isRecord(value.coverage) ? value.coverage : {},
    warnings: stringWarnings(value.warnings),
    archive_members: members.flatMap((item) =>
      isRecord(item) && typeof item.path === "string"
        ? [
            {
              path: item.path,
              status: typeof item.status === "string" ? item.status : "unknown",
              size: typeof item.size === "number" ? item.size : undefined,
            },
          ]
        : [],
    ),
  };
}

export function parseContent(value: unknown): AttachmentContent {
  if (
    !isRecord(value) ||
    !(value.next_cursor === null || typeof value.next_cursor === "string") ||
    typeof value.complete !== "boolean"
  )
    throw new Error("附件分页内容格式无效");
  return {
    segments: segments(value.segments),
    next_cursor: value.next_cursor,
    complete: value.complete,
  };
}

export function locatorLabel(locator: Record<string, unknown>) {
  const labels: Record<string, string> = {
    page: "页",
    slide: "幻灯片",
    sheet: "工作表",
    cell: "单元格",
    cell_range: "范围",
    paragraph: "段落",
    block: "正文块",
    section: "节",
    area: "区域",
    row: "行",
    column: "列",
    start: "字符起点",
    end: "字符终点",
    image: "图片",
    member: "成员",
    table: "表格",
    table_path: "嵌套表格路径",
    part: "文档部分",
    derived: "预览来源",
    page_basis: "页码依据",
    shape: "对象",
    path: "成员",
    zip_member: "成员",
    start_line: "起始行",
    end_line: "结束行",
    line_start: "起始行",
    line_end: "结束行",
  };
  return (
    Object.entries(locator)
      .sort(([a], [b]) => {
        const order = [
          "zip_member",
          "member",
          "path",
          "page",
          "pages",
          "slide",
          "sheet",
          "cell",
          "cell_range",
          "section",
          "area",
          "block",
          "paragraph",
          "table",
          "row",
          "column",
          "shape",
          "image",
          "line_start",
          "start_line",
          "line_end",
          "end_line",
        ];
        return (
          (order.includes(a) ? order.indexOf(a) : 100) -
          (order.includes(b) ? order.indexOf(b) : 100)
        );
      })
      .flatMap(([key, value]) =>
        key === "pages" &&
        Array.isArray(value) &&
        value.every(
          (v) => typeof v === "number" && Number.isSafeInteger(v) && v > 0,
        )
          ? [`页 ${value.join(",")}`]
          : ["node", "coord_origin"].includes(key)
            ? []
            : (typeof value === "string" || typeof value === "number") &&
                Number.isFinite(typeof value === "number" ? value : 0)
              ? [
                  `${key === "page" && locator.page_basis === "conversion" ? "转换副本页" : (labels[key] ?? key)} ${key === "area" || key === "derived" || key === "page_basis" ? (({ header: "页眉", footer: "页脚", full_page: "整页", converted_office_pdf: "Office转换副本", conversion: "转换副本" } as Record<string, string>)[String(value)] ?? value) : value}`,
                ]
              : [],
      )
      .join(" · ") || "原始片段"
  );
}
