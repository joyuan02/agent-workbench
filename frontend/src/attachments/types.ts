export type AttachmentSelector = {
  segment_ids?: string[];
  pages?: number[];
  slides?: number[];
  sheet?: string;
  cell_range?: string;
  zip_members?: string[];
};

export type AttachmentRef = {
  attachment_id: string;
  version_id: string;
  representation_id: string | null;
  selector: AttachmentSelector;
  include_images: boolean;
};

export type AttachmentRepresentation = {
  id: string;
  sha256: string;
  status: string;
  coverage: Record<string, unknown>;
  warnings: string[];
  page_count?: number | null;
};

export type AttachmentSummary = {
  id: string;
  revision?: number;
  referenced?: boolean;
  reused?: boolean;
  conversation_id: string;
  name: string;
  version_id: string;
  version: number;
  sha256: string;
  size: number;
  mime: string;
  format: string;
  status: string;
  representation: AttachmentRepresentation | null;
  job: {
    id: string;
    revision: number;
    status: string;
    error: { code: string; message: string } | null;
  } | null;
  created_at?: number;
};

export type AttachmentSegment = {
  id: string;
  kind: string;
  text: string;
  locator: Record<string, unknown>;
  text_length?: number;
  label?: string;
};

export type AttachmentManifest = {
  complete?: boolean;
  status?: string;
  page_count?: number | null;
  segments: AttachmentSegment[];
  warnings: string[];
  coverage: Record<string, unknown>;
  archive_members: {
    path: string;
    status: string;
    size?: number;
  }[];
  assets: AttachmentAsset[];
};

export type AttachmentAsset = {
  id: string;
  mime: string;
  size: number;
  sha256: string;
};

export type AttachmentContent = {
  segments: AttachmentSegment[];
  next_cursor: string | null;
  complete: boolean;
};

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function isUuid(value: unknown): value is string {
  return (
    typeof value === "string" &&
    /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(value)
  );
}

export function parseAttachment(value: unknown): AttachmentSummary {
  if (
    !isRecord(value) ||
    !isUuid(value.id) ||
    !isUuid(value.version_id) ||
    !isUuid(value.conversation_id) ||
    typeof value.name !== "string" ||
    !Number.isSafeInteger(value.version) ||
    Number(value.version) < 1 ||
    typeof value.sha256 !== "string" ||
    !/^[a-f0-9]{64}$/i.test(value.sha256) ||
    typeof value.status !== "string" ||
    typeof value.mime !== "string" ||
    typeof value.format !== "string" ||
    typeof value.size !== "number" ||
    !Number.isSafeInteger(value.size) ||
    value.size < 0
  )
    throw new Error("附件状态格式无效，请刷新后重试");
  const representation = value.representation;
  const job = value.job;
  return {
    id: value.id,
    revision: typeof value.revision === "number" ? value.revision : undefined,
    referenced: value.referenced === true,
    reused: value.reused === true,
    conversation_id: value.conversation_id,
    name: value.name,
    version_id: value.version_id,
    version: Number(value.version),
    sha256: value.sha256,
    size: value.size,
    mime: value.mime,
    format: value.format,
    status: value.status,
    representation:
      isRecord(representation) &&
      isUuid(representation.id) &&
      typeof representation.sha256 === "string" &&
      typeof representation.status === "string"
        ? {
            id: representation.id,
            sha256: representation.sha256,
            status: representation.status,
            coverage: isRecord(representation.coverage)
              ? representation.coverage
              : {},
            warnings: stringWarnings(representation.warnings),
            page_count:
              typeof representation.page_count === "number"
                ? representation.page_count
                : null,
          }
        : null,
    job:
      isRecord(job) &&
      isUuid(job.id) &&
      Number.isSafeInteger(job.revision) &&
      typeof job.status === "string"
        ? {
            id: job.id,
            revision: Number(job.revision),
            status: job.status,
            error:
              isRecord(job.error) && typeof job.error.message === "string"
                ? {
                    code:
                      typeof job.error.code === "string"
                        ? job.error.code
                        : "parse_failed",
                    message: job.error.message,
                  }
                : null,
          }
        : null,
    created_at:
      typeof value.created_at === "number" ? value.created_at : undefined,
  };
}

export function stringWarnings(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item) =>
    typeof item === "string"
      ? [item]
      : isRecord(item) && typeof item.message === "string"
        ? [item.message]
        : [],
  );
}

export const statusLabels: Record<string, string> = {
  uploaded: "上传完成",
  queued: "等待解析",
  pending: "等待解析",
  running: "解析中",
  parsing: "解析中",
  ready: "解析可用",
  succeeded: "解析可用",
  partial: "部分可用",
  failed: "解析失败",
  cancelled: "已取消",
  unsupported: "暂不支持解析",
  needs_selection: "请选择解析范围",
  unavailable: "解析环境未就绪",
  cancel_requested: "正在取消",
};

export function attachmentStatus(item: AttachmentSummary) {
  if (
    item.job &&
    ["queued", "running", "cancel_requested"].includes(item.job.status)
  )
    return item.job.status;
  return (
    item.status || item.representation?.status || item.job?.status || "unknown"
  );
}

export function refFor(item: AttachmentSummary): AttachmentRef {
  return {
    attachment_id: item.id,
    version_id: item.version_id,
    representation_id: item.representation?.id ?? null,
    selector: {},
    include_images: false,
  };
}

export function formatBytes(bytes: number) {
  return bytes < 1024
    ? `${bytes} B`
    : bytes < 1024 * 1024
      ? `${(bytes / 1024).toFixed(1)} KB`
      : `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

export function parseNumberRange(value: string): number[] {
  if (!value.trim()) return [];
  const values = new Set<number>();
  for (const part of value.split(/[,，]/)) {
    const match = /^\s*(\d+)(?:\s*-\s*(\d+))?\s*$/.exec(part);
    if (!match) throw new Error("范围请使用 1,3-5 的格式");
    const start = Number(match[1]),
      end = Number(match[2] ?? match[1]);
    if (start < 1 || end < start || end > 10000 || end - start >= 200)
      throw new Error("页码或幻灯片范围无效，单次最多选择 200 项");
    for (let n = start; n <= end; n++) values.add(n);
    if (values.size > 200) throw new Error("单次最多选择 200 项");
  }
  return [...values].sort((a, b) => a - b);
}

export function selectorLabel(selector: AttachmentSelector) {
  const parts = [
    selector.pages?.length ? `页 ${selector.pages.join(",")}` : "",
    selector.slides?.length ? `幻灯片 ${selector.slides.join(",")}` : "",
    selector.sheet ?? "",
    selector.cell_range ?? "",
    selector.segment_ids?.length ? `${selector.segment_ids.length} 个片段` : "",
    selector.zip_members?.length
      ? `${selector.zip_members.length} 个归档成员`
      : "",
  ].filter(Boolean);
  return parts.join(" · ") || "全部可用范围";
}
