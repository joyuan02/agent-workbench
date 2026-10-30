import { useEffect, useRef, useState } from "react";
import { request } from "../api";
import { ErrorNote, Loading, Modal } from "../components/ui";
import {
  isRecord,
  isUuid,
  selectorLabel,
  type AttachmentSelector,
} from "./types";
import { locatorLabel } from "./manifest";
import "./attachments.css";

export type Citation = {
  id: string;
  href: string;
  name: string;
  version: number;
  locator: Record<string, unknown>;
};
export function parseCitations(value: unknown): Citation[] {
  if (!Array.isArray(value)) return [];
  return value.slice(0, 100).flatMap((item) =>
    isRecord(item) &&
    typeof item.id === "string" &&
    /^[a-f0-9]{64}$/.test(item.id) &&
    typeof item.href === "string" &&
    item.href.startsWith("#attachment/") &&
    typeof item.name === "string" &&
    typeof item.version === "number" &&
    Number.isSafeInteger(item.version) &&
    item.version > 0 &&
    isRecord(item.locator) &&
    item.position_verified === true
      ? [
          {
            id: item.id,
            href: item.href,
            name: item.name,
            version: item.version,
            locator: item.locator,
          },
        ]
      : [],
  );
}
export function citationLabel(citation: Citation) {
  return `${citation.name} · ${locatorLabel(citation.locator)}`;
}

type Span = {
  id: string;
  locator: Record<string, unknown>;
  start?: number;
  end?: number;
};
type ReadingRow = {
  id: string;
  kind: string;
  state: string;
  source: {
    name: string;
    version: number | null;
    selector: AttachmentSelector;
  };
  step: { name: string; attempt: number; attempt_status?: string };
  payload: Record<string, unknown>;
};
function parseSpans(value: unknown): Span[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item) =>
    isRecord(item) && typeof item.id === "string" && isRecord(item.locator)
      ? [
          {
            id: item.id,
            locator: item.locator,
            ...(typeof item.start === "number" &&
            Number.isSafeInteger(item.start)
              ? { start: item.start }
              : {}),
            ...(typeof item.end === "number" && Number.isSafeInteger(item.end)
              ? { end: item.end }
              : {}),
          },
        ]
      : [],
  );
}
export function parseRows(value: unknown): {
  items: ReadingRow[];
  next_cursor: string | null;
  execution_status: string | null;
  legacy_context_available: boolean;
} {
  if (
    !isRecord(value) ||
    !Array.isArray(value.items) ||
    !(value.next_cursor === null || typeof value.next_cursor === "string")
  )
    throw new Error("阅读记录格式不可用");
  const items = value.items.map((row): ReadingRow => {
    if (
      !isRecord(row) ||
      !isUuid(row.id) ||
      typeof row.kind !== "string" ||
      typeof row.state !== "string" ||
      !isRecord(row.source) ||
      !isRecord(row.step) ||
      !isRecord(row.payload)
    )
      throw new Error("阅读记录来源不完整");
    return {
      id: row.id,
      kind: row.kind,
      state: row.state,
      source: {
        name: typeof row.source.name === "string" ? row.source.name : "附件",
        version:
          typeof row.source.version === "number" &&
          Number.isSafeInteger(row.source.version) &&
          row.source.version > 0
            ? row.source.version
            : null,
        selector: safeSelector(row.source.selector),
      },
      step: {
        name: typeof row.step.name === "string" ? row.step.name : "智能体",
        attempt: typeof row.step.attempt === "number" ? row.step.attempt : 0,
        attempt_status:
          typeof row.step.attempt_status === "string"
            ? row.step.attempt_status
            : undefined,
      },
      payload: row.payload,
    };
  });
  return {
    items,
    next_cursor: value.next_cursor,
    execution_status:
      typeof value.execution_status === "string"
        ? value.execution_status
        : null,
    legacy_context_available: value.legacy_context_available === true,
  };
}

function safeSelector(value: unknown): AttachmentSelector {
  if (!isRecord(value)) return {};
  const result: AttachmentSelector = {};
  for (const key of ["pages", "slides"] as const)
    if (
      Array.isArray(value[key]) &&
      value[key].every(
        (n) => typeof n === "number" && Number.isSafeInteger(n) && n > 0,
      )
    )
      result[key] = value[key];
  for (const key of ["segment_ids", "zip_members"] as const)
    if (
      Array.isArray(value[key]) &&
      value[key].every((n) => typeof n === "string")
    )
      result[key] = value[key];
  for (const key of ["sheet", "cell_range"] as const)
    if (typeof value[key] === "string") result[key] = value[key];
  return result;
}

function StepCoverage({
  messageId,
  recordId,
}: {
  messageId: string;
  recordId: string;
}) {
  const [open, setOpen] = useState(false),
    [data, setData] = useState<Record<string, unknown>>(),
    [items, setItems] = useState<Record<string, unknown>[]>([]),
    [next, setNext] = useState<number | null>(),
    [busy, setBusy] = useState(false),
    [error, setError] = useState<string>();
  const active = useRef<AbortController | null>(null);
  const load = async (offset = 0) => {
    const abort = new AbortController();
    active.current?.abort();
    active.current = abort;
    setBusy(true);
    setError(undefined);
    try {
      const value = await request<unknown>(
        `/messages/${messageId}/attachment-evidence/${recordId}/coverage?offset=${offset}`,
        { signal: abort.signal },
      );
      if (abort.signal.aborted) return;
      if (
        !isRecord(value) ||
        !isRecord(value.totals) ||
        !Array.isArray(value.items) ||
        !(value.next_offset === null || typeof value.next_offset === "number")
      )
        throw new Error("范围记录格式不可用");
      setData(value.totals);
      const nextItems = value.items.filter(isRecord);
      setItems((old) => (offset ? [...old, ...nextItems] : nextItems));
      setNext(value.next_offset);
    } catch (cause) {
      if (!abort.signal.aborted)
        setError(cause instanceof Error ? cause.message : "范围读取失败");
    } finally {
      if (!abort.signal.aborted) setBusy(false);
    }
  };
  useEffect(() => () => active.current?.abort(), [messageId, recordId]);
  return (
    <div className="step-reading-coverage">
      <button
        className="button ghost"
        onClick={() => {
          setOpen((v) => !v);
          if (!open && !data) void load();
        }}
      >
        {open ? "收起累计范围" : "查看该步骤累计范围及未载入内容"}
      </button>
      {open && (
        <>
          <ErrorNote message={error} />
          {data && (
            <>
              <p>
                按本步骤全部记录核对：授权的解析片段共{" "}
                {typeof data.segments === "number" ? data.segments : "未知"}{" "}
                个；已有提交确认的文字{" "}
                {typeof data.submitted_characters === "number"
                  ? data.submitted_characters
                  : "未知"}{" "}
                字符，工具回读{" "}
                {typeof data.tool_read_characters === "number"
                  ? data.tool_read_characters
                  : "未知"}{" "}
                字符，尚无提交确认的文字{" "}
                {typeof data.not_confirmed_submitted_characters === "number"
                  ? data.not_confirmed_submitted_characters
                  : "未知"}{" "}
                字符。
              </p>
              <ul>
                {items.map((item, i) => (
                  <li key={typeof item.id === "string" ? item.id : i}>
                    {locatorLabel(isRecord(item.locator) ? item.locator : {})} ·{" "}
                    {typeof item.submitted_characters === "number"
                      ? item.submitted_characters
                      : "未知"}
                    /
                    {typeof item.characters === "number"
                      ? item.characters
                      : "未知"}{" "}
                    字符已确认提交
                    {item.image_submitted === true ? " · 图像已提交" : ""}
                  </li>
                ))}
              </ul>
              <small>
                仅统计当前解析出来且获准的范围；未解析的内容另见警告。提交确认不等于模型理解。
              </small>
            </>
          )}
          {busy && <Loading />}
          {next !== null && next !== undefined && (
            <button
              className="button secondary"
              disabled={busy}
              onClick={() => void load(next)}
            >
              显示后续范围
            </button>
          )}
        </>
      )}
    </div>
  );
}

export function ParsingCoverage({
  coverage,
  complete,
  status,
  pageCount,
}: {
  coverage: Record<string, unknown>;
  complete?: boolean;
  status?: string;
  pageCount?: number | null;
}) {
  const partial = status === "partial" || complete === false;
  return (
    <div className="attachment-coverage-summary">
      <p>
        {partial
          ? "部分解析可用，存在未处理或未确认的内容。"
          : status === "ready" || complete === true
            ? "静态解析可用。"
            : "静态解析覆盖情况尚未完整记录。"}
        {pageCount ? ` 文件记录 ${pageCount} 页。` : ""}
      </p>
      {coverage.text === "native_and_region_ocr" && (
        <p>文字来自原生提取与区域 OCR，识别结果需核对。</p>
      )}
      {coverage.pagination === "logical_blocks_not_rendered_pages" && (
        <p>Word 按正文块、段落及表格定位；未生成原件页码。</p>
      )}
      {coverage.formulas === "not_evaluated" && <p>公式未执行或重算。</p>}
      {coverage.formulas === "formula_and_stored_cache" && (
        <p>公式未重算；已有缓存值可能不是最新结果。</p>
      )}
      {coverage.rendering === "not_rendered_slides" && (
        <p>已提取幻灯片对象，尚未生成整页画面。</p>
      )}
      {coverage.rendering === "converted_office_pages" && (
        <p>
          页面来自 Office
          转换副本，字体、布局和分页可能变化；原生文字与图像分析分别记录。
        </p>
      )}
      {typeof coverage.converted_page_count==='number' && <p>转换副本共 {coverage.converted_page_count} 页；预览生成范围另见警告，不代表原件分页已核验。</p>}
      {coverage.conversion_fidelity === "not_verified" && (
        <p>转换副本版式尚未验证，请核对原件。</p>
      )}
      <small>
        解析、输入载入和模型理解分别记录；解析完成不能证明已理解全部内容。
      </small>
    </div>
  );
}

function SpanList({ title, spans }: { title: string; spans: Span[] }) {
  const [all, setAll] = useState(false);
  const seen = new Set<string>();
  const unique = spans.filter((span) => {
    const key = JSON.stringify([span.id, span.start, span.end]);
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
  if (!unique.length) return <p>{title}：本记录未见文字范围。</p>;
  return (
    <details className="reading-ranges">
      <summary>
        {title} · {unique.length} 个片段范围
      </summary>
      <ul>
        {unique.slice(0, all ? undefined : 25).map((s, i) => (
          <li key={s.id + ":" + i}>
            {locatorLabel(s.locator)}
            {s.start !== undefined && s.end !== undefined
              ? ` · 字符 ${s.start}–${s.end}`
              : " · 字符范围未记录"}
          </li>
        ))}
      </ul>
      {unique.length > 25 && !all && (
        <button className="button ghost" onClick={() => setAll(true)}>
          显示本记录其余范围
        </button>
      )}
    </details>
  );
}

export function ReadingRecord({
  row,
  messageId,
}: {
  row: ReadingRow;
  messageId: string;
}) {
  const states: Record<string, string> = {
    sent: "已提交模型请求（已收到服务响应）",
    prepared: "输入已准备，提交状态待确认",
    not_sent: "未发送模型请求／演示执行",
    unknown: "模型请求提交状态未确认",
    read: "工具已回读原文",
    searched: "已检索匹配位置，尚不代表回读全文",
  };
  const loaded = parseSpans(row.payload.loaded_segments),
    reads = parseSpans(row.payload.read_segments),
    actualReads = parseSpans(row.payload.segments);
  const images = Array.isArray(row.payload.images)
    ? row.payload.images.filter(isRecord)
    : [];
  const total =
    typeof row.payload.total_segments === "number"
      ? row.payload.total_segments
      : null;
  const loadedCount = new Set(loaded.map((s) => s.id)).size;
  return (
    <section className="reading-record">
      <strong>
        {row.source.name}
        {row.source.version ? ` · v${row.source.version}` : ""}
      </strong>
      <small>
        {row.step.name} · 请求 {row.step.attempt} ·{" "}
        {selectorLabel(row.source.selector)}
      </small>
      <p className="reading-state">{states[row.state] ?? "读取状态未记录"}</p>
      {row.step.attempt_status === "failed" && (
        <p className="notice">
          本次模型请求失败；已发生的读取与提交记录仍保留。
        </p>
      )}
      {Array.isArray(row.payload.warnings) &&
        row.payload.warnings.map((warning, i) => {
          const text =
            typeof warning === "string"
              ? warning
              : isRecord(warning) && typeof warning.message === "string"
                ? warning.message
                : null;
          return text ? (
            <p className="notice" key={i}>
              {text}
            </p>
          ) : null;
        })}
      <StepCoverage messageId={messageId} recordId={row.id} />
      {row.kind === "search" ? (
        <p>
          本次返回匹配{" "}
          {typeof row.payload.matches === "number"
            ? row.payload.matches
            : "未知"}{" "}
          项。{row.payload.parser_complete !== true ? "存在未解析内容。" : ""}
          {row.payload.index_complete !== true
            ? "索引未覆盖全部授权文字。"
            : ""}
          搜索片段不增加工具回读字符；引用前需回读原文。
        </p>
      ) : row.kind === "input" ? (
        <>
          <ParsingCoverage
            coverage={
              isRecord(row.payload.coverage) ? row.payload.coverage : {}
            }
            complete={
              typeof row.payload.parser_complete === "boolean"
                ? row.payload.parser_complete
                : undefined
            }
            status={
              typeof row.payload.parser_status === "string"
                ? row.payload.parser_status
                : undefined
            }
          />
          {total !== null && (
            <p>
              授权范围内共 {total} 个片段，本次初始载入 {loadedCount}{" "}
              个；片段可能只载入部分文字。
            </p>
          )}
          <SpanList title="初始载入范围" spans={loaded} />
          <SpanList title="随本次请求提供的回读内容" spans={reads} />
          <p>
            {row.state === "sent" && images.length
              ? `图像已随请求提交：${images.length} 张。`
              : row.state === "not_sent" && images.length
                ? `已准备 ${images.length} 张图像，但未发送。`
                : images.length
                  ? `已准备 ${images.length} 张图像，提交状态未确认。`
                  : "本次记录没有已确认发送的图像。"}
          </p>
          {images.length > 0 && (
            <ul>
              {images.map((a, i) => (
                <li key={String(a.asset_id ?? i)}>
                  {locatorLabel(isRecord(a.locator) ? a.locator : {})}
                </li>
              ))}
            </ul>
          )}
        </>
      ) : (
        <>
          <SpanList title="工具取得的文字范围" spans={actualReads} />
          <p>工具回读成功与后续是否提交模型请求分别记录。</p>
        </>
      )}
    </section>
  );
}

export function ReadingDialog({
  messageId,
  onClose,
}: {
  messageId: string;
  onClose: () => void;
}) {
  const [rows, setRows] = useState<ReadingRow[]>([]),
    [next, setNext] = useState<string | null>(),
    [busy, setBusy] = useState(false),
    [error, setError] = useState<string>(),
    [status, setStatus] = useState<string | null>(null);
  const controller = useRef<AbortController | null>(null),
    epoch = useRef(0);
  useEffect(() => {
    const selected = ++epoch.current;
    const abort = new AbortController();
    controller.current = abort;
    setBusy(true);
    setRows([]);
    setError(undefined);
    void request<unknown>(`/messages/${messageId}/attachment-evidence`, {
      signal: abort.signal,
    })
      .then((value) => {
        if (abort.signal.aborted || selected !== epoch.current) return;
        const data = parseRows(value);
        setRows(data.items);
        setNext(data.next_cursor);
        setStatus(data.execution_status);
      })
      .catch((cause) => {
        if (!abort.signal.aborted)
          setError(cause instanceof Error ? cause.message : "读取记录失败");
      })
      .finally(() => {
        if (!abort.signal.aborted) setBusy(false);
      });
    return () => {
      epoch.current++;
      abort.abort();
      controller.current?.abort();
    };
  }, [messageId]);
  const loadMore = async () => {
    if (!next || busy) return;
    const selected = epoch.current,
      abort = new AbortController();
    controller.current = abort;
    setBusy(true);
    setError(undefined);
    try {
      const data = parseRows(
        await request(
          `/messages/${messageId}/attachment-evidence?cursor=${encodeURIComponent(next)}`,
          { signal: abort.signal },
        ),
      );
      if (abort.signal.aborted || selected !== epoch.current) return;
      setRows((old) => [...old, ...data.items]);
      setNext(data.next_cursor);
    } catch (cause) {
      if (!abort.signal.aborted)
        setError(cause instanceof Error ? cause.message : "读取后续记录失败");
    } finally {
      if (!abort.signal.aborted) setBusy(false);
    }
  };
  return (
    <Modal title="资料阅读记录" onClose={onClose} wide>
      <p className="notice">
        这里只说明静态解析、实际载入、回读和请求提交情况，不证明模型理解或结论正确。查看原文不会增加模型读取记录。
      </p>
      <ErrorNote message={error} />
      {rows.map((row) => (
        <ReadingRecord key={row.id} row={row} messageId={messageId} />
      ))}
      {busy && <Loading />}
      {!busy && !rows.length && !error && (
        <p>
          {status === "draft"
            ? "本次安排尚未开始，未产生模型读取记录。"
            : "本次没有详细读取记录；历史执行或尚未开始的步骤不能据此判断为没有读取。"}
        </p>
      )}
      {next && (
        <>
          <p className="muted">当前仅显示已加载的记录，后续记录尚未展示。</p>
          <button
            className="button secondary"
            disabled={busy}
            onClick={() => void loadMore()}
          >
            读取后续记录
          </button>
        </>
      )}
    </Modal>
  );
}

export function CitationDialog({
  messageId,
  citation,
  onClose,
}: {
  messageId: string;
  citation: Citation;
  onClose: () => void;
}) {
  const [detail, setDetail] = useState<Record<string, unknown>>(),
    [error, setError] = useState<string>();
  useEffect(() => {
    const abort = new AbortController();
    setDetail(undefined);
    setError(undefined);
    void request<unknown>(
      `/messages/${messageId}/attachment-citations/${citation.id}`,
      { signal: abort.signal },
    )
      .then((value) => {
        if (abort.signal.aborted) return;
        if (
          !isRecord(value) ||
          value.id !== citation.id ||
          value.href !== citation.href ||
          typeof value.quote !== "string" ||
          !isRecord(value.locator) ||
          value.position_verified !== true
        )
          throw new Error("来源位置校验失败");
        setDetail(value);
      })
      .catch((cause) => {
        if (!abort.signal.aborted)
          setError(cause instanceof Error ? cause.message : "原文暂不可用");
      });
    return () => abort.abort();
  }, [messageId, citation.id, citation.href]);
  return (
    <Modal title="引用原文与位置" onClose={onClose} wide>
      <strong>
        {citation.name} · v{citation.version}
      </strong>
      <p>{locatorLabel(citation.locator)}</p>
      <ErrorNote message={error} />
      {!detail && !error && <Loading />}
      {detail && (
        <>
          <p className="muted">
            原文位置及固定版本已核对；结论是否得到原文支持仍需审查。
          </p>
          <pre className="citation-excerpt" aria-label="定位原文">
            {typeof detail.before === "string" ? detail.before : ""}
            <mark>{String(detail.quote)}</mark>
            {typeof detail.after === "string" ? detail.after : ""}
          </pre>
          <p className="muted">
            高亮部分为引用文字，周围文字仅供当前预览。字符范围{" "}
            {String(detail.start)}–{String(detail.end)}。
          </p>
          <details className="citation-source-info">
            <summary>固定来源信息</summary>
            <p>原件 SHA256：{String(detail.sha256)}</p>
            <p>解析版本 SHA256：{String(detail.representation_sha256)}</p>
          </details>
        </>
      )}
    </Modal>
  );
}
