import { useEffect, useRef, useState } from "react";
import { request } from "../api";
import { ErrorNote, Field, Modal } from "../components/ui";
import { assertProjection, locatorLabel, parseContent } from "./manifest";
import { isRecord } from "./types";
import type { SelectedAttachment } from "./useAttachments";

type Hit = {
  name: string;
  source_id: string;
  segment_id: string;
  locator: Record<string, unknown>;
  snippet: string;
  read_arguments: Record<string, unknown>;
};
export function AttachmentSearch({
  conversationId,
  selected,
  onClose,
}: {
  conversationId: string;
  selected: SelectedAttachment[];
  onClose: () => void;
}) {
  const [query, setQuery] = useState(""),
    [hits, setHits] = useState<Hit[]>([]),
    [note, setNote] = useState("");
  const [busy, setBusy] = useState(false),
    [error, setError] = useState<string>(),
    [original, setOriginal] = useState("");
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), [conversationId]);
  const search = async () => {
    active.current?.abort();
    const abort = new AbortController();
    active.current = abort;
    setBusy(true);
    setError(undefined);
    setOriginal("");
    setHits([]);
    try {
      const result = await request<unknown>(
        `/conversations/${conversationId}/attachments/search`,
        {
          method: "POST",
          body: JSON.stringify({
            query,
            attachment_refs: selected.map((s) => s.ref),
          }),
          signal: abort.signal,
        },
      );
      if (abort.signal.aborted) return;
      if (
        !isRecord(result) ||
        !Array.isArray(result.results) ||
        !Array.isArray(result.scopes)
      )
        throw new Error("检索回执格式不可用");
      const allowed = new Set(
        selected.map(
          (s) => `attachment:${s.ref.version_id}:${s.ref.representation_id}`,
        ),
      );
      const parsed = result.results.map((hit): Hit => {
        if (
          !isRecord(hit) ||
          typeof hit.source_id !== "string" ||
          !allowed.has(hit.source_id) ||
          typeof hit.name !== "string" ||
          typeof hit.segment_id !== "string" ||
          typeof hit.snippet !== "string" ||
          !isRecord(hit.locator) ||
          !isRecord(hit.read_arguments)
        )
          throw new Error("检索来源不在当前选择内");
        return hit as Hit;
      });
      setHits(parsed);
      const incomplete = result.scopes.some(
        (s) => isRecord(s) && s.parser_complete !== true,
      );
      setNote(
        `${parsed.length ? `找到 ${result.total_matches} 个匹配位置${result.has_more ? "，当前显示部分结果，请缩小关键词" : ""}` : "已解析文字中未找到匹配"}。${incomplete ? "所选资料存在未解析内容。" : ""}${result.index_complete !== true ? "检索资源范围未覆盖全部文字。" : ""}检索命中不等于已回读全文，未命中不证明原件没有该内容。`,
      );
    } catch (cause) {
      if (!abort.signal.aborted)
        setError(cause instanceof Error ? cause.message : "检索失败");
    } finally {
      if (!abort.signal.aborted) setBusy(false);
    }
  };
  const read = async (hit: Hit) => {
    active.current?.abort();
    const abort = new AbortController();
    active.current = abort;
    setError(undefined);
    setOriginal("");
    const entry = selected.find(
      (s) =>
        hit.source_id ===
        `attachment:${s.ref.version_id}:${s.ref.representation_id}`,
    );
    if (!entry) return;
    try {
      const value = await request<unknown>(
        `/conversations/${conversationId}/attachments/search-read`,
        {
          method: "POST",
          body: JSON.stringify({
            attachment_ref: entry.ref,
            selector: hit.read_arguments.selector,
            cursor: hit.read_arguments.cursor,
          }),
          signal: abort.signal,
        },
      );
      if (abort.signal.aborted) return;
      assertProjection(value, entry.ref);
      const content = parseContent(value);
      setOriginal(content.segments.map((s) => s.text).join("\n\n"));
    } catch (cause) {
      if (!abort.signal.aborted)
        setError(cause instanceof Error ? cause.message : "原文读取失败");
    }
  };
  return (
    <Modal title="检索已选附件" onClose={onClose} wide>
      <p className="notice">
        只检索当前选中的固定版本及范围，不调用联网服务或模型。查看原文不会增加模型的阅读记录。
      </p>
      <Field
        label="关键词或短语"
        help="填写要查找的原文关键词，可用空格分隔多个词。支持文字和数字匹配；不会自动推断同义词。"
      >
        <input
          value={query}
          maxLength={500}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              e.stopPropagation();
              void search();
            }
          }}
        />
      </Field>
      <button
        type="button"
        className="button primary"
        disabled={busy || !query.trim()}
        onClick={() => void search()}
      >
        {busy ? "正在检索…" : "检索"}
      </button>
      <ErrorNote message={error} />
      {note && <p role="status">{note}</p>}
      <div className="attachment-search-results">
        {hits.map((hit, i) => (
          <section
            className="reading-record"
            key={hit.source_id + hit.segment_id + i}
          >
            <strong>
              {hit.name} · {locatorLabel(hit.locator)}
            </strong>
            <p className="citation-excerpt">{hit.snippet}</p>
            <button
              type="button"
              className="button secondary"
              onClick={() => void read(hit)}
            >
              查看此处原文
            </button>
          </section>
        ))}
      </div>
      {original && (
        <section aria-label="检索位置原文">
          <h3>原文片段</h3>
          <pre className="citation-excerpt">{original}</pre>
        </section>
      )}
    </Modal>
  );
}
