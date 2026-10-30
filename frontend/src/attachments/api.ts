import { ApiError, getAccessToken, request } from "../api";
import { parseAttachment, type AttachmentSummary } from "./types";

function errorMessage(value: unknown, fallback: string) {
  return typeof value === "object" &&
    value !== null &&
    "message" in value &&
    typeof value.message === "string"
    ? value.message
    : fallback;
}

export function versionPath(item: Pick<AttachmentSummary, "id" | "version">) {
  return `/attachments/${encodeURIComponent(item.id)}/versions/${item.version}`;
}

export async function listAttachments(
  conversationId: string,
  signal: AbortSignal,
) {
  const response = await request<unknown>(
    `/conversations/${conversationId}/attachments`,
    { signal },
  );
  if (!Array.isArray(response)) throw new Error("附件列表格式无效");
  return response
    .map(parseAttachment)
    .filter((item) => item.conversation_id === conversationId);
}

export function uploadAttachment(
  conversationId: string,
  file: File,
  signal: AbortSignal,
  onProgress: (value: number) => void,
  key: string,
): Promise<AttachmentSummary> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    const abort = () => xhr.abort();
    const finish = () => signal.removeEventListener("abort", abort);
    if (signal.aborted) {
      reject(new DOMException("上传已取消", "AbortError"));
      return;
    }
    xhr.open("POST", `/api/conversations/${conversationId}/attachments`);
    const token = getAccessToken();
    if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`);
    xhr.setRequestHeader("Idempotency-Key", key);
    xhr.responseType = "json";
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable)
        onProgress(
          Math.min(100, Math.round((event.loaded * 100) / event.total)),
        );
    };
    xhr.onload = () => {
      finish();
      if (xhr.status < 200 || xhr.status >= 300) {
        reject(
          new ApiError(
            xhr.status,
            errorMessage(xhr.response, `上传失败（${xhr.status}）`),
          ),
        );
        return;
      }
      try {
        const item = parseAttachment(xhr.response);
        if (item.conversation_id !== conversationId)
          throw new Error("附件会话归属不匹配");
        resolve(item);
      } catch (error) {
        reject(error);
      }
    };
    xhr.onerror = () => {
      finish();
      reject(new Error("上传连接中断；可保留草稿后重试"));
    };
    xhr.onabort = () => {
      finish();
      reject(new DOMException("上传已取消", "AbortError"));
    };
    signal.addEventListener("abort", abort, { once: true });
    const body = new FormData();
    body.append("file", file, file.name);
    xhr.send(body);
  });
}

export async function originalBlob(
  item: Pick<AttachmentSummary, "id" | "version">,
  signal?: AbortSignal,
) {
  const token = getAccessToken();
  const response = await fetch("/api" + versionPath(item) + "/original", {
    signal,
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
  if (!response.ok) throw new ApiError(response.status, "附件原件暂不可下载");
  return response.blob();
}

export async function downloadAttachment(
  item: Pick<AttachmentSummary, "id" | "version" | "name">,
) {
  const blob = await originalBlob(item);
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = item.name.split(/[\\/]/).pop() || "attachment";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
