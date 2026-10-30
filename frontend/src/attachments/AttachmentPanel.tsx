import { useState } from "react";
import { FileText, X } from "lucide-react";
import { ErrorNote, Modal } from "../components/ui";
import { request } from "../api";
import { AttachmentPreview } from "./AttachmentPreview";
import { AttachmentSearch } from "./AttachmentSearch";
import { HelpTip } from "../components/HelpTip";
import { downloadAttachment } from "./api";
import {
  attachmentStatus,
  formatBytes,
  refFor,
  selectorLabel,
  statusLabels,
  type AttachmentSummary,
} from "./types";
import type { AttachmentController } from "./useAttachments";
import "./attachments.css";

export function AttachmentPanel({
  controller,
  disabled = false,
  vision = "unknown",
}: {
  controller: AttachmentController;
  disabled?: boolean;
  vision?: "supported" | "unsupported" | "unknown";
}) {
  const [preview, setPreview] = useState<AttachmentSummary>();
  const [searching, setSearching] = useState(false);
  const [error, setError] = useState<string>();
  const [removal, setRemoval] = useState<AttachmentSummary>();
  const [removing, setRemoving] = useState(false);
  const [environment, setEnvironment] = useState<{
    checks: { id: string; label: string; ready: boolean; message: string }[];
  }>();
  const [checking, setChecking] = useState(false);
  const checkEnvironment = async (refresh = false) => {
    setChecking(true);
    try {
      setEnvironment(
        await request(`/attachment-environment?refresh=${refresh}`),
      );
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "环境检查失败");
    } finally {
      setChecking(false);
    }
  };
  const selected =
    preview &&
    controller.selected.find(
      (entry) => entry.ref.version_id === preview.version_id,
    );
  const download = (item: AttachmentSummary) =>
    void downloadAttachment(item).catch((cause: unknown) =>
      setError(cause instanceof Error ? cause.message : "原件下载失败"),
    );
  const currentPreview =
    selected?.item ??
    controller.items.find((item) => item.version_id === preview?.version_id) ??
    preview;
  return (
    <div className="attachment-panel" aria-label="会话附件">
      <ErrorNote message={controller.error || error} />
      {controller.selected.length > 0 && (
        <button
          type="button"
          className="button ghost"
          disabled={disabled || controller.blockers.length > 0}
          onClick={() => setSearching(true)}
        >
          检索已选附件
        </button>
      )}
      {searching && (
        <AttachmentSearch
          conversationId={controller.conversationId}
          selected={controller.selected}
          onClose={() => setSearching(false)}
        />
      )}
      {controller.notice && (
        <p className="notice" role="status">
          {controller.notice}
        </p>
      )}
      {controller.error && (
        <button className="button ghost" onClick={controller.refresh}>
          刷新附件状态
        </button>
      )}
      {controller.uploads.map((upload) => (
        <div
          className="attachment-card"
          key={upload.id}
          data-testid="attachment-upload"
        >
          <FileText size={17} />
          <div className="attachment-card-body">
            <strong>{upload.name}</strong>
            <small>
              {formatBytes(upload.size)} ·{" "}
              {upload.status === "uploading"
                ? `上传中 ${upload.progress}%`
                : upload.status === "cancelled"
                  ? "上传已取消"
                  : "上传失败"}
            </small>
            {upload.status === "uploading" && (
              <progress
                aria-label={upload.name + "上传进度"}
                max={100}
                value={upload.progress}
              />
            )}
            {upload.error && <p className="error-note">{upload.error}</p>}
          </div>
          {upload.status === "uploading" ? (
            <button
              className="button ghost"
              onClick={() => controller.cancelUpload(upload.id)}
            >
              取消上传
            </button>
          ) : (
            <button
              className="button ghost"
              disabled={disabled}
              onClick={() => controller.retryUpload(upload)}
            >
              重试上传
            </button>
          )}
          <button
            className="icon-button"
            aria-label={"移除上传 " + upload.name}
            onClick={() => controller.removeUpload(upload.id)}
          >
            <X size={14} />
          </button>
        </div>
      ))}
      {controller.selected.map(({ item, ref }) => (
        <div
          className="attachment-card"
          key={ref.version_id}
          data-testid="selected-attachment"
        >
          <FileText size={17} />
          <div className="attachment-card-body">
            <strong>{item.name}</strong>
            <small>
              {formatBytes(item.size)} · v{item.version} ·{" "}
              {statusLabels[attachmentStatus(item)] ?? "状态未知"}
            </small>
            <small>{selectorLabel(ref.selector)}</small>
            {item.job?.error && (
              <p className="error-note">{item.job.error.message}</p>
            )}
            {item.representation?.warnings.map((warning, index) => (
              <small className="attachment-warning" key={index}>
                {warning}
              </small>
            ))}
            {[
              "png",
              "jpg",
              "jpeg",
              "webp",
              "gif",
              "bmp",
              "tif",
              "tiff",
              "pdf",
              "doc",
              "docx",
              "xlsx",
              "pptx",
              "zip",
            ].includes(item.format) && (
              <label
                className="attachment-vision-choice"
                title={
                  vision === "unsupported"
                    ? "当前模型仅支持文字；图片分析需选择支持图像输入的模型"
                    : "按需将已提取的图片随消息发送，供当前模型分析"
                }
              >
                <input
                  type="checkbox"
                  checked={ref.include_images}
                  aria-label="分析图片与图表"
                  disabled={
                    disabled ||
                    (vision === "unsupported" && !ref.include_images)
                  }
                  onChange={(event) =>
                    controller.changeRef(ref.version_id, {
                      ...ref,
                      include_images: event.target.checked,
                    })
                  }
                />
                分析图片与图表
                <HelpTip label="分析图片与图表">
                  将选定范围的可用图像随请求交给支持图像输入的模型。需要在模型连接中确认图像能力；取消后仍可读取已解析文字。OCR
                  在本机执行，图片分析使用所选模型。
                </HelpTip>
              </label>
            )}
          </div>
          <div className="attachment-card-actions">
            <button className="button ghost" onClick={() => setPreview(item)}>
              预览与范围
            </button>
            <button className="button ghost" onClick={() => download(item)}>
              原件
            </button>
            {item.job && ["queued", "running"].includes(item.job.status) && (
              <button
                className="button ghost"
                disabled={disabled}
                onClick={() => void controller.action(item, "cancel")}
              >
                取消解析
              </button>
            )}
            {item.job &&
              ["failed", "cancelled", "unavailable"].includes(
                attachmentStatus(item),
              ) && (
                <button
                  className="button ghost"
                  disabled={disabled}
                  onClick={() => void controller.action(item, "retry")}
                >
                  重试解析
                </button>
              )}
          </div>
          <button
            className="icon-button"
            aria-label={"移除附件 " + item.name}
            title="从本次消息移除，保留已上传文件"
            disabled={disabled}
            onClick={() => controller.remove(ref.version_id)}
          >
            <X size={14} />
          </button>
        </div>
      ))}
      {controller.selected.some((entry) => entry.ref.include_images) && (
        <p className="muted attachment-vision-note">
          {vision === "supported"
            ? "发送消息时，会同时把已提取的可用图片交给当前模型分析；文字和表格照常读取。"
            : vision === "unsupported"
              ? "当前模型仅支持文字。请取消图片分析，或选择明确支持图片的模型。"
              : "图片分析需要先在“运行时 → 模型连接 → 模型能力与请求名额”确认图像输入支持。取消此选项仍可读取已解析的文字和表格。"}
        </p>
      )}
      {controller.hasPending && (
        <p className="notice" role="status">
          附件尚未全部就绪，消息保留为草稿。解析完成后请手动发送。
        </p>
      )}
      <details
        className="attachment-library"
        onToggle={(event) => {
          if (event.currentTarget.open) controller.refresh();
        }}
      >
        <summary>
          选择已有附件
          {controller.items.length ? ` · ${controller.items.length}` : ""}
        </summary>
        {controller.loading && <p className="muted">正在读取附件…</p>}
        {!controller.loading && !controller.items.length && (
          <p className="muted">
            本会话尚无附件，可多选文件、拖入文件或粘贴图片。
          </p>
        )}
        {controller.items.map((item) => (
          <div key={item.version_id} className="attachment-library-item">
            <label>
              <input
                type="checkbox"
                disabled={disabled}
                checked={controller.selected.some(
                  (entry) => entry.ref.version_id === item.version_id,
                )}
                onChange={() => controller.toggle(item)}
              />
              <span>
                {item.name}
                <small>
                  v{item.version} ·{" "}
                  {statusLabels[attachmentStatus(item)] ?? "状态未知"}
                </small>
              </span>
            </label>
            <button className="button ghost" onClick={() => setPreview(item)}>
              预览
            </button>
            <button
              className="button ghost"
              disabled={disabled || !item.revision}
              onClick={() => setRemoval(item)}
            >
              {item.referenced ? "移出列表" : "删除"}
            </button>
          </div>
        ))}
      </details>
      <details
        className="attachment-environment"
        onToggle={(event) => {
          if (event.currentTarget.open && !environment && !checking)
            void checkEnvironment();
        }}
      >
        <summary>解析环境状态</summary>
        <p className="muted">
          检查本机解析依赖、离线模型和 DOC 转换环境，不调用对话模型。
        </p>
        {checking && <p role="status">正在检查本机环境…</p>}
        {environment?.checks.map((check) => (
          <p key={check.id}>
            <strong>
              {check.label}：{check.ready ? "可用" : "未就绪"}
            </strong>
            <br />
            <small>{check.message}</small>
          </p>
        ))}
        <button
          className="button ghost"
          disabled={checking}
          onClick={() => void checkEnvironment(true)}
        >
          重新检查环境
        </button>
      </details>
      {removal && (
        <Modal
          title={removal.referenced ? "从附件列表移除" : "删除附件"}
          onClose={() => {
            if (!removing) setRemoval(undefined);
          }}
        >
          <p>{removal.name}</p>
          <p>
            {removal.referenced
              ? "此附件已被消息或任务引用。移出列表后，历史消息中的来源和下载仍会保留。"
              : "将取消仍在运行的解析，并回收没有其他引用的原件及解析文件。删除后无法从本会话恢复。"}
          </p>
          <div className="form-actions">
            <button
              className="button ghost"
              disabled={removing}
              onClick={() => setRemoval(undefined)}
            >
              取消
            </button>
            <button
              className={
                removal.referenced ? "button primary" : "button danger"
              }
              disabled={removing}
              onClick={async () => {
                setRemoving(true);
                try {
                  await controller.removeStored(
                    removal,
                    removal.referenced ? "hide" : "delete",
                  );
                  setRemoval(undefined);
                } finally {
                  setRemoving(false);
                }
              }}
            >
              {removing
                ? "正在处理…"
                : removal.referenced
                  ? "确认移出列表"
                  : "确认删除附件"}
            </button>
          </div>
        </Modal>
      )}
      {preview && currentPreview && (
        <AttachmentPreview
          key={
            preview.version_id +
            ":" +
            (selected?.ref.representation_id ??
              preview.representation?.id ??
              "pending")
          }
          item={currentPreview}
          reference={selected?.ref ?? refFor(currentPreview)}
          onClose={() => setPreview(undefined)}
          onReparse={
            !disabled
              ? async () => {
                  await controller.action(
                    currentPreview,
                    "retry",
                    selected?.ref.selector.zip_members
                      ? { zip_members: selected.ref.selector.zip_members }
                      : undefined,
                  );
                  setPreview(undefined);
                }
              : undefined
          }
          onRenderOffice={
            !disabled
              ? async () => {
                  await controller.action(currentPreview, "retry", {
                    office_preview: true,
                  });
                  setPreview(undefined);
                }
              : undefined
          }
          onChange={
            selected && !disabled
              ? (reference) =>
                  controller.changeRef(preview.version_id, reference)
              : undefined
          }
          onParseMembers={
            !disabled
              ? (paths) =>
                  controller.action(currentPreview, "retry", {
                    zip_members: paths,
                  })
              : undefined
          }
        />
      )}
    </div>
  );
}
