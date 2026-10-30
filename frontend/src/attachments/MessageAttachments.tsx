import { useState } from "react";
import { FileText } from "lucide-react";
import { request } from "../api";
import { ErrorNote } from "../components/ui";
import { AttachmentPreview } from "./AttachmentPreview";
import { downloadAttachment } from "./api";
import {
  isRecord,
  isUuid,
  parseAttachment,
  selectorLabel,
  type AttachmentRef,
  type AttachmentSelector,
  type AttachmentSummary,
} from "./types";
import "./attachments.css";

type FrozenCard = {
  ref: AttachmentRef;
  name: string;
  version: number | null;
  sha256: string | null;
};
export function parseFrozenCards(value: unknown): {
  cards: FrozenCard[];
  invalid: boolean;
} {
  if (value === undefined || value === null)
    return { cards: [], invalid: false };
  if (!Array.isArray(value)) return { cards: [], invalid: true };
  const cards: FrozenCard[] = [];
  let invalid = false;
  for (const item of value) {
    if (
      !isRecord(item) ||
      !isUuid(item.attachment_id) ||
      !isUuid(item.version_id) ||
      !(item.representation_id === null || isUuid(item.representation_id)) ||
      !isRecord(item.selector)
    ) {
      invalid = true;
      continue;
    }
    const knownSelectors = [
      "segment_ids",
      "zip_members",
      "pages",
      "slides",
      "sheet",
      "cell_range",
    ];
    const selectorValue = item.selector;
    if (
      Object.keys(selectorValue).some((key) => !knownSelectors.includes(key)) ||
      ["segment_ids", "zip_members"].some(
        (key) =>
          selectorValue[key] !== undefined &&
          selectorValue[key] !== null &&
          (!Array.isArray(selectorValue[key]) ||
            !selectorValue[key].every(
              (entry: unknown) => typeof entry === "string",
            )),
      ) ||
      ["pages", "slides"].some(
        (key) =>
          selectorValue[key] !== undefined &&
          selectorValue[key] !== null &&
          (!Array.isArray(selectorValue[key]) ||
            !selectorValue[key].every(
              (entry: unknown) =>
                typeof entry === "number" &&
                Number.isSafeInteger(entry) &&
                entry > 0,
            )),
      ) ||
      ["sheet", "cell_range"].some(
        (key) =>
          selectorValue[key] !== undefined &&
          selectorValue[key] !== null &&
          typeof selectorValue[key] !== "string",
      )
    ) {
      invalid = true;
      continue;
    }
    const selector: AttachmentSelector = {};
    for (const key of ["segment_ids", "zip_members"] as const) {
      const values = item.selector[key];
      if (
        Array.isArray(values) &&
        values.every((entry) => typeof entry === "string")
      )
        selector[key] = values;
    }
    for (const key of ["pages", "slides"] as const) {
      const values = item.selector[key];
      if (
        Array.isArray(values) &&
        values.every(
          (entry) =>
            typeof entry === "number" &&
            Number.isSafeInteger(entry) &&
            entry > 0,
        )
      )
        selector[key] = values;
    }
    for (const key of ["sheet", "cell_range"] as const)
      if (typeof item.selector[key] === "string")
        selector[key] = item.selector[key];
    cards.push({
      name: typeof item.name === "string" ? item.name : "附件",
      version:
        typeof item.version === "number" &&
        Number.isSafeInteger(item.version) &&
        item.version > 0
          ? item.version
          : null,
      sha256: typeof item.sha256 === "string" ? item.sha256 : null,
      ref: {
        attachment_id: item.attachment_id,
        version_id: item.version_id,
        representation_id: item.representation_id,
        selector,
        include_images: item.include_images === true,
      },
    });
  }
  return { cards, invalid };
}

function FrozenAttachmentCard({
  card,
  readingAvailable = false,
}: {
  card: FrozenCard;
  readingAvailable?: boolean;
}) {
  const [preview, setPreview] = useState<AttachmentSummary>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const open = async () => {
    if (!card.version) return;
    setBusy(true);
    setError(undefined);
    try {
      const item = parseAttachment(
        await request<unknown>(
          `/attachments/${card.ref.attachment_id}/versions/${card.version}`,
        ),
      );
      if (
        item.version_id !== card.ref.version_id ||
        (card.sha256 && item.sha256 !== card.sha256)
      )
        throw new Error("附件版本校验失败，请查看执行输入");
      setPreview(item);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "附件预览失败");
    } finally {
      setBusy(false);
    }
  };
  return (
    <div
      className="attachment-card frozen-attachment"
      data-testid="message-attachment"
    >
      <FileText size={17} />
      <div className="attachment-card-body">
        <strong>{card.name}</strong>
        <small>
          已引用{card.version ? ` · v${card.version}` : " · 版本已冻结"} ·{" "}
          {selectorLabel(card.ref.selector)}
        </small>
        <small>
          {readingAvailable
            ? "实际载入、回读与图像提交情况见资料阅读记录"
            : card.ref.include_images
              ? "已请求视觉输入；阅读回执未提供"
              : "结构与文字引用；阅读回执未提供"}
        </small>
        <ErrorNote message={error} />
      </div>
      <div className="attachment-card-actions">
        <button
          className="button ghost"
          disabled={busy || !card.version}
          onClick={() => void open()}
        >
          预览来源
        </button>
        <button
          className="button ghost"
          disabled={!card.version}
          onClick={() => {
            if (card.version)
              void downloadAttachment({
                id: card.ref.attachment_id,
                version: card.version,
                name: card.name,
              }).catch((cause: unknown) =>
                setError(
                  cause instanceof Error ? cause.message : "原件下载失败",
                ),
              );
          }}
        >
          下载原件
        </button>
      </div>
      {preview && (
        <AttachmentPreview
          key={preview.version_id + ":" + card.ref.representation_id}
          item={preview}
          reference={card.ref}
          onClose={() => setPreview(undefined)}
        />
      )}
    </div>
  );
}

export function MessageAttachments({
  value,
  readingAvailable = false,
}: {
  value: unknown;
  readingAvailable?: boolean;
}) {
  const { cards, invalid } = parseFrozenCards(value);
  if (!cards.length && !invalid) return null;
  return (
    <div className="message-attachments" aria-label="消息附件来源">
      {cards.map((card, index) => (
        <FrozenAttachmentCard
          key={card.ref.version_id + ":" + index}
          card={card}
          readingAvailable={readingAvailable}
        />
      ))}
      {invalid && (
        <p className="notice">
          部分附件来源信息不可用，请查看该次执行的输入记录。
        </p>
      )}
    </div>
  );
}
