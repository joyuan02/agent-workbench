import { useCallback, useEffect, useRef, useState } from "react";
import { post, request } from "../api";
import { listAttachments, uploadAttachment, versionPath } from "./api";
import {
  isRecord,
  parseAttachment,
  refFor,
  type AttachmentRef,
  type AttachmentSummary,
} from "./types";

export type SelectedAttachment = {
  item: AttachmentSummary;
  ref: AttachmentRef;
};
export type UploadState = {
  id: string;
  name: string;
  size: number;
  progress: number;
  status: "uploading" | "failed" | "cancelled";
  error?: string;
  file: File;
  key: string;
};
const drafts = new Map<string, SelectedAttachment[]>();
function restoredAttachments(id: string): SelectedAttachment[] {
  try {
    const values = JSON.parse(
      sessionStorage.getItem("workbench-attachment-draft-" + id) ?? "[]",
    );
    if (!Array.isArray(values)) return [];
    return values
      .slice(0, 20)
      .filter((entry) => entry && isRecord(entry.ref))
      .map((entry) => ({
        item: parseAttachment(entry.item),
        ref: entry.ref as AttachmentRef,
      }));
  } catch {
    return [];
  }
}
const ready = new Set(["ready", "partial"]);
const pending = new Set([
  "queued",
  "running",
  "pending",
  "parsing",
  "cancel_requested",
]);
const fileTypes =
  /\.(txt|md|markdown|json|csv|tsv|py|js|jsx|ts|tsx|yaml|yml|xml|html|css|log|toml|ini|sql|sh|c|cpp|h|java|go|rs|pdf|doc|docx|xlsx|pptx|zip|png|jpe?g|webp|gif|bmp|tiff?)$/i;

export function useAttachments(conversationId: string) {
  const [items, setItems] = useState<AttachmentSummary[]>([]);
  const [selected, setSelected] = useState<SelectedAttachment[]>(
    () => drafts.get(conversationId) ?? restoredAttachments(conversationId),
  );
  const [uploads, setUploads] = useState<UploadState[]>([]);
  const [error, setError] = useState<string>();
  const [notice, setNotice] = useState<string>();
  const [loading, setLoading] = useState(true);
  const [revision, setRevision] = useState(0);
  const generation = useRef(0);
  const currentId = useRef(conversationId);
  currentId.current = conversationId;
  const operations = useRef(new Map<string, AbortController>());
  const selectedNow = useRef(selected);
  selectedNow.current = selected;
  const uploadsNow = useRef(uploads);
  uploadsNow.current = uploads;
  const updateSelection = useCallback(
    (
      next:
        | SelectedAttachment[]
        | ((previous: SelectedAttachment[]) => SelectedAttachment[]),
    ) => {
      setSelected((previous) => {
        const value = typeof next === "function" ? next(previous) : next;
        selectedNow.current = value;
        drafts.set(conversationId, value);
        try {
          sessionStorage.setItem(
            "workbench-attachment-draft-" + conversationId,
            JSON.stringify(value),
          );
        } catch {
          /* The in-memory attachment draft remains available. */
        }
        return value;
      });
    },
    [conversationId],
  );
  useEffect(() => {
    const token = ++generation.current;
    setItems([]);
    setUploads([]);
    setSelected(
      drafts.get(conversationId) ?? restoredAttachments(conversationId),
    );
    setError(undefined);
    setNotice(undefined);
    setLoading(true);
    return () => {
      if (generation.current === token) generation.current++;
      for (const controller of operations.current.values()) controller.abort();
      operations.current.clear();
    };
  }, [conversationId]);
  useEffect(() => {
    const token = generation.current;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    let active = true;
    const load = async () => {
      try {
        const result = await listAttachments(conversationId, controller.signal);
        if (
          !active ||
          token !== generation.current ||
          currentId.current !== conversationId
        )
          return;
        setItems(result);
        setError(undefined);
        updateSelection((previous) =>
          previous.map((entry) => {
            const item = result.find(
              (value) => value.version_id === entry.ref.version_id,
            );
            if (
              !item ||
              (entry.ref.representation_id &&
                item.representation?.id !== entry.ref.representation_id)
            )
              return entry;
            return {
              item,
              ref:
                !entry.ref.representation_id &&
                !pending.has(item.job?.status ?? item.status) &&
                item.representation &&
                ready.has(item.representation.status)
                  ? { ...entry.ref, representation_id: item.representation.id }
                  : entry.ref,
            };
          }),
        );
        if (
          result.some((item) => pending.has(item.job?.status ?? item.status)) ||
          selectedNow.current.some((entry) =>
            pending.has(entry.item.job?.status ?? entry.item.status),
          )
        )
          timer = setTimeout(() => void load(), 1500);
      } catch (cause) {
        if (
          active &&
          !controller.signal.aborted &&
          currentId.current === conversationId
        )
          setError(cause instanceof Error ? cause.message : "附件列表读取失败");
        if (
          active &&
          !controller.signal.aborted &&
          selectedNow.current.some((entry) =>
            pending.has(entry.item.job?.status ?? entry.item.status),
          )
        )
          timer = setTimeout(() => void load(), 3000);
      } finally {
        if (active) setLoading(false);
      }
    };
    void load();
    return () => {
      active = false;
      controller.abort();
      if (timer) clearTimeout(timer);
    };
  }, [conversationId, revision, updateSelection]);

  const uploadOne = useCallback(
    async (
      file: File,
      id: string = crypto.randomUUID(),
      key: string = crypto.randomUUID(),
    ) => {
      const token = generation.current;
      const controller = new AbortController();
      operations.current.set(id, controller);
      setUploads((previous) => [
        ...previous.filter((entry) => entry.id !== id),
        {
          id,
          key,
          file,
          name: file.name,
          size: file.size,
          progress: 0,
          status: "uploading",
        },
      ]);
      const current = () =>
        token === generation.current && currentId.current === conversationId;
      try {
        const item = await uploadAttachment(
          conversationId,
          file,
          controller.signal,
          (progress) => {
            if (current())
              setUploads((previous) =>
                previous.map((entry) =>
                  entry.id === id ? { ...entry, progress } : entry,
                ),
              );
          },
          key,
        );
        if (!current() || controller.signal.aborted) return;
        if (item.reused) setNotice(`已复用本会话已有附件：${item.name}`);
        setItems((previous) => [
          item,
          ...previous.filter((value) => value.id !== item.id),
        ]);
        updateSelection((previous) =>
          previous.some((entry) => entry.ref.version_id === item.version_id)
            ? previous
            : [...previous, { item, ref: refFor(item) }],
        );
        setUploads((previous) => previous.filter((entry) => entry.id !== id));
        setRevision((value) => value + 1);
      } catch (cause) {
        if (current())
          setUploads((previous) =>
            previous.map((entry) =>
              entry.id === id
                ? {
                    ...entry,
                    status: controller.signal.aborted ? "cancelled" : "failed",
                    error: cause instanceof Error ? cause.message : "上传失败",
                  }
                : entry,
            ),
          );
      } finally {
        if (operations.current.get(id) === controller)
          operations.current.delete(id);
      }
    },
    [conversationId, updateSelection],
  );

  const addFiles = useCallback(
    (files: File[]) => {
      setError(undefined);
      const count = selectedNow.current.length + uploadsNow.current.length;
      let bytes =
        selectedNow.current.reduce(
          (total, entry) => total + entry.item.size,
          0,
        ) + uploadsNow.current.reduce((total, entry) => total + entry.size, 0);
      const accepted: File[] = [];
      for (const file of files) {
        const image =
          /^image\//.test(file.type) ||
          /\.(png|jpe?g|webp|gif|bmp|tiff?)$/i.test(file.name);
        if (!fileTypes.test(file.name)) {
          setError(
            "文件格式暂不支持，请选择文本、图片、PDF、Office 文档或 ZIP",
          );
          continue;
        }
        if (file.size > (image ? 20 : 50) * 1024 * 1024) {
          setError(image ? "单张图片最多 20 MB" : "单份附件最多 50 MB");
          continue;
        }
        if (
          count + accepted.length >= 20 ||
          bytes + file.size > 100 * 1024 * 1024
        ) {
          setError("每次最多引用 20 份附件、合计 100 MB");
          break;
        }
        accepted.push(file);
        bytes += file.size;
      }
      // Reserve the batch synchronously so a second drop cannot bypass the UI budget.
      uploadsNow.current = [
        ...uploadsNow.current,
        ...accepted.map((file) => ({
          id: "pending-" + crypto.randomUUID(),
          key: "",
          file,
          name: file.name,
          size: file.size,
          progress: 0,
          status: "uploading" as const,
        })),
      ];
      for (const file of accepted) void uploadOne(file);
    },
    [uploadOne],
  );

  const toggle = (item: AttachmentSummary) => {
    setError(undefined);
    updateSelection((previous) => {
      if (previous.some((entry) => entry.ref.version_id === item.version_id))
        return previous.filter(
          (entry) => entry.ref.version_id !== item.version_id,
        );
      if (
        previous.length + uploads.length >= 20 ||
        previous.reduce((sum, entry) => sum + entry.item.size, 0) + item.size >
          100 * 1024 * 1024
      ) {
        setError("每次最多引用 20 份附件、合计 100 MB");
        return previous;
      }
      return [...previous, { item, ref: refFor(item) }];
    });
  };
  const selectImported = (imported: AttachmentSummary[]) => {
    updateSelection((previous) => {
      const seen = new Set(previous.map((entry) => entry.ref.version_id));
      const added: SelectedAttachment[] = [];
      let size = previous.reduce((sum, entry) => sum + entry.item.size, 0);
      for (const item of imported) {
        if (seen.has(item.version_id)) continue;
        if (
          previous.length + added.length + uploadsNow.current.length >= 20 ||
          size + item.size > 100 * 1024 * 1024
        )
          break;
        seen.add(item.version_id);
        added.push({ item, ref: refFor(item) });
        size += item.size;
      }
      return [...previous, ...added];
    });
    setRevision((value) => value + 1);
  };
  const changeRef = (versionId: string, value: AttachmentRef) =>
    updateSelection((previous) =>
      previous.map((entry) =>
        entry.ref.version_id === versionId ? { ...entry, ref: value } : entry,
      ),
    );
  const action = async (
    item: AttachmentSummary,
    kind: "retry" | "cancel",
    options?: {
      zip_members?: string[];
      office_preview?: boolean;
      ocr?: boolean;
      render?: boolean;
    },
  ) => {
    if (!item.job) return;
    const token = generation.current;
    try {
      const result = await post<unknown>(
        `/attachment-jobs/${item.job.id}/actions`,
        {
          action: kind,
          expected_revision: item.job.revision,
          ...(options ? { options } : {}),
        },
      );
      if (token !== generation.current || currentId.current !== conversationId)
        return;
      if (isRecord(result) && result.version) {
        const updated = parseAttachment(result.version);
        if (
          updated.conversation_id !== conversationId ||
          updated.version_id !== item.version_id
        )
          throw new Error("附件版本归属不匹配");
        setItems((previous) =>
          previous.map((value) =>
            value.version_id === updated.version_id ? updated : value,
          ),
        );
        if (kind === "retry")
          updateSelection((previous) =>
            previous.map((entry) =>
              entry.ref.version_id === updated.version_id
                ? {
                    item: updated,
                    ref: { ...entry.ref, representation_id: null },
                  }
                : entry,
            ),
          );
      }
      setRevision((value) => value + 1);
    } catch (cause) {
      if (token === generation.current && currentId.current === conversationId)
        setError(cause instanceof Error ? cause.message : "附件操作失败");
    }
  };
  const reloadVersion = async (entry: SelectedAttachment) => {
    const token = generation.current;
    const updated = parseAttachment(
      await request<unknown>(versionPath(entry.item)),
    );
    if (
      token === generation.current &&
      updated.conversation_id === conversationId
    )
      updateSelection((previous) =>
        previous.map((value) =>
          value.ref.version_id === updated.version_id
            ? { ...value, item: updated, ref: refFor(updated) }
            : value,
        ),
      );
  };
  const blockers = selected.filter(
    (entry) =>
      !entry.ref.representation_id ||
      !entry.item.representation ||
      !ready.has(entry.item.representation.status),
  );
  const removeStored = async (
    item: AttachmentSummary,
    kind: "delete" | "hide",
  ) => {
    const token = generation.current;
    if (!item.revision) {
      setError("附件管理功能需要新版 API，请刷新并确认服务已更新");
      return;
    }
    try {
      await post(`/attachments/${item.id}/removal`, {
        action: kind,
        expected_revision: item.revision,
      });
      if (token !== generation.current || currentId.current !== conversationId)
        return;
      setItems((previous) => previous.filter((value) => value.id !== item.id));
      updateSelection((previous) =>
        previous.filter((entry) => entry.item.id !== item.id),
      );
      setNotice(
        kind === "hide"
          ? "已从附件列表移除，历史消息引用仍然保留。"
          : "已删除附件入口；后台会在解析停止后回收无共享引用的文件。",
      );
      setRevision((value) => value + 1);
    } catch (cause) {
      if (
        token === generation.current &&
        currentId.current === conversationId
      ) {
        setError(cause instanceof Error ? cause.message : "附件删除失败");
      }
    }
  };
  return {
    conversationId,
    items,
    selected,
    uploads,
    error,
    notice,
    removeStored,
    loading,
    blockers,
    hasPending: blockers.length > 0 || uploads.length > 0,
    addFiles,
    selectImported,
    toggle,
    changeRef,
    action,
    reloadVersion,
    remove: (versionId: string) =>
      updateSelection((previous) =>
        previous.filter((entry) => entry.ref.version_id !== versionId),
      ),
    clear: () => {
      updateSelection([]);
      setRevision((value) => value + 1);
    },
    retryUpload: (entry: UploadState) =>
      void uploadOne(entry.file, entry.id, entry.key),
    cancelUpload: (id: string) => operations.current.get(id)?.abort(),
    removeUpload: (id: string) => {
      operations.current.get(id)?.abort();
      setUploads((previous) => previous.filter((entry) => entry.id !== id));
    },
    refresh: () => setRevision((value) => value + 1),
  };
}

export type AttachmentController = ReturnType<typeof useAttachments>;
