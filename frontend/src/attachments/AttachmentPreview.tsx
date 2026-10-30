import { useEffect, useRef, useState } from "react";
import { getAccessToken, request } from "../api";
import { ErrorNote, Loading, Modal } from "../components/ui";
import { downloadAttachment, originalBlob, versionPath } from "./api";
import {
  assertProjection,
  locatorLabel,
  parseContent,
  parseManifest,
} from "./manifest";
import {
  parseNumberRange,
  selectorLabel,
  statusLabels,
  attachmentStatus,
  type AttachmentContent,
  type AttachmentManifest,
  type AttachmentRef,
  type AttachmentSummary,
  type AttachmentAsset,
} from "./types";
import "./attachments.css";
import { ParsingCoverage } from "./ReadingEvidence";

const safeImage = /^image\/(png|jpeg|webp|gif|bmp)$/i;

function ImagePreview({
  item,
  asset,
  representationId,
}: {
  item: AttachmentSummary;
  asset?: AttachmentAsset;
  representationId?: string | null;
}) {
  const [url, setUrl] = useState<string>();
  const [error, setError] = useState<string>();
  useEffect(() => {
    const controller = new AbortController();
    let objectUrl: string | undefined;
    setUrl(undefined);
    setError(undefined);
    void (async () => {
      try {
        let blob: Blob;
        if (asset && representationId) {
          const token = getAccessToken();
          const response = await fetch(
            `/api${versionPath(item)}/representations/${representationId}/assets/${encodeURIComponent(asset.id)}`,
            {
              signal: controller.signal,
              headers: token ? { Authorization: `Bearer ${token}` } : {},
            },
          );
          if (!response.ok) throw new Error("页面预览暂不可用");
          blob = await response.blob();
        } else blob = await originalBlob(item, controller.signal);
        if (controller.signal.aborted) return;
        if (!safeImage.test(blob.type))
          throw new Error("此原件不支持直接图像预览，可下载查看");
        objectUrl = URL.createObjectURL(blob);
        setUrl(objectUrl);
      } catch (cause) {
        if (!controller.signal.aborted)
          setError(cause instanceof Error ? cause.message : "图像预览失败");
      }
    })();
    return () => {
      controller.abort();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [item.id, item.version_id, representationId, asset?.id]);
  return (
    <div className="attachment-image-preview">
      <ErrorNote message={error} />
      {url ? (
        <img src={url} alt={asset ? "选定附件页面预览" : item.name} />
      ) : (
        !error && <Loading />
      )}
    </div>
  );
}

export function AttachmentPreview({
  item,
  reference,
  onChange,
  onParseMembers,
  onRenderOffice,
  onReparse,
  onClose,
}: {
  item: AttachmentSummary;
  reference: AttachmentRef;
  onChange?: (value: AttachmentRef) => void;
  onParseMembers?: (paths: string[]) => Promise<void>;
  onRenderOffice?: () => Promise<void>;
  onReparse?: () => Promise<void>;
  onClose: () => void;
}) {
  const [manifest, setManifest] = useState<AttachmentManifest>();
  const [pages, setPages] = useState<AttachmentContent[]>([]);
  const [cursor, setCursor] = useState<string | null>();
  const [error, setError] = useState<string>();
  const [loading, setLoading] = useState(false);
  const [revision, setRevision] = useState(0);
  const [nextBusy, setNextBusy] = useState(false);
  const [tab, setTab] = useState<"content" | "scope">(
    attachmentStatus(item) === "needs_selection" ? "scope" : "content",
  );
  const generation = useRef(0);
  const paging = useRef<AbortController | null>(null);
  const [selection, setSelection] = useState(reference);
  const [pageRange, setPageRange] = useState(
    reference.selector.pages?.join(",") ?? "",
  );
  const [slideRange, setSlideRange] = useState(
    reference.selector.slides?.join(",") ?? "",
  );
  const [sheet, setSheet] = useState(reference.selector.sheet ?? "");
  const [cellRange, setCellRange] = useState(
    reference.selector.cell_range ?? "",
  );
  const [members, setMembers] = useState(
    reference.selector.zip_members?.join("\n") ?? "",
  );
  const [visibleCount, setVisibleCount] = useState(100);
  const [imageAsset, setImageAsset] = useState<AttachmentAsset>();
  const base = reference.representation_id
    ? `${versionPath(item)}/representations/${reference.representation_id}`
    : null;
  const selectorQuery = encodeURIComponent(JSON.stringify(reference.selector));
  useEffect(() => {
    const token = ++generation.current;
    const controller = new AbortController();
    setManifest(undefined);
    setPages([]);
    setCursor(undefined);
    setError(undefined);
    setLoading(!!base);
    if (!base) return;
    void (async () => {
      try {
        const directory = await request<unknown>(base + "/manifest", {
          signal: controller.signal,
        });
        if (controller.signal.aborted) return;
        assertProjection(directory, reference);
        const parsedManifest = parseManifest(directory);
        setManifest(parsedManifest);
        if (["ready", "partial"].includes(attachmentStatus(item))) {
          const content = await request<unknown>(
            base + "/content?limit=20&selector=" + selectorQuery,
            { signal: controller.signal },
          );
          if (controller.signal.aborted || token !== generation.current) return;
          assertProjection(content, reference);
          const parsedContent = parseContent(content);
          setPages([parsedContent]);
          setCursor(parsedContent.next_cursor);
        }
      } catch (cause) {
        if (!controller.signal.aborted)
          setError(cause instanceof Error ? cause.message : "附件预览读取失败");
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    })();
    return () => {
      generation.current++;
      controller.abort();
      paging.current?.abort();
    };
  }, [base, selectorQuery, revision]);
  const loadMore = async () => {
    if (!base || !cursor || nextBusy) return;
    const target = base,
      next = cursor;
    const token = generation.current;
    const controller = new AbortController();
    paging.current = controller;
    setNextBusy(true);
    try {
      const response = await request<unknown>(
        `${target}/content?limit=20&cursor=${encodeURIComponent(next)}&selector=${selectorQuery}`,
        { signal: controller.signal },
      );
      assertProjection(response, reference);
      const result = parseContent(response);
      if (controller.signal.aborted || token !== generation.current) return;
      setPages((previous) => [...previous, result]);
      setCursor(result.next_cursor);
    } catch (cause) {
      if (!controller.signal.aborted && token === generation.current)
        setError(cause instanceof Error ? cause.message : "后续内容读取失败");
    } finally {
      if (!controller.signal.aborted && token === generation.current)
        setNextBusy(false);
      if (paging.current === controller) paging.current = null;
    }
  };
  const parsedMembers = () => {
    const paths = members
      .split(/\r?\n/)
      .map((value) => value.trim())
      .filter(Boolean);
    if (
      paths.some(
        (path) =>
          path.startsWith("/") ||
          path.includes("\\") ||
          path.split("/").includes(".."),
      )
    )
      throw new Error("归档成员必须为清单中的相对路径");
    if (paths.length > 100 || paths.some((path) => path.length > 500))
      throw new Error("单次最多选择 100 个归档成员，路径最多 500 字符");
    return [...new Set(paths)];
  };
  const apply = () => {
    try {
      if ((selection.selector.segment_ids?.length ?? 0) > 200)
        throw new Error("单次最多选择 200 个片段");
      const chosenPages = parseNumberRange(pageRange),
        chosenSlides = parseNumberRange(slideRange),
        zipMembers = parsedMembers();
      if (
        cellRange.trim() &&
        !/^[a-z]{1,3}[1-9]\d*(?::[a-z]{1,3}[1-9]\d*)?$/i.test(cellRange.trim())
      )
        throw new Error("单元格范围请使用 A1 或 A1:C20");
      const selector = {
        ...(selection.selector.segment_ids?.length
          ? { segment_ids: selection.selector.segment_ids }
          : {}),
        ...(chosenPages.length ? { pages: chosenPages } : {}),
        ...(chosenSlides.length ? { slides: chosenSlides } : {}),
        ...(sheet.trim() ? { sheet: sheet.trim() } : {}),
        ...(cellRange.trim()
          ? { cell_range: cellRange.trim().toUpperCase() }
          : {}),
        ...(zipMembers.length ? { zip_members: zipMembers } : {}),
      };
      onChange?.({ ...selection, selector });
      onClose();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "范围无效");
    }
  };
  return (
    <Modal title={item.name} onClose={onClose} wide>
      {onReparse && !['running','queued'].includes(attachmentStatus(item)) && <div className="notice"><button type="button" className="button secondary" onClick={()=>void onReparse()}>重新解析</button><small>使用当前解析器生成新版本，历史引用不变。完成后请核对新版的内容与引用范围。</small></div>}
      <div className="attachment-preview-summary">
        <span>
          原件 v{item.version} ·{" "}
          {statusLabels[attachmentStatus(item)] ?? "状态未知"}
        </span>
        <button
          className="button secondary"
          onClick={() =>
            void downloadAttachment(item).catch((cause: unknown) =>
              setError(cause instanceof Error ? cause.message : "下载失败"),
            )
          }
        >
          下载原件
        </button>
      </div>
      <p className="muted">
        当前引用：{selectorLabel(reference.selector)}
        。解析可用不代表模型已读取或完成视觉分析。
      </p>
      {onRenderOffice &&
        ["doc", "docx", "pptx", "xlsx"].includes(item.format) && (
          <div className="notice">
            <button
              type="button"
              className="button secondary"
              disabled={
                attachmentStatus(item) === "running" ||
                attachmentStatus(item) === "queued"
              }
              onClick={() => void onRenderOffice()}
            >
              生成页面预览
            </button>
            <small>
              按需创建新的解析版本，保留历史引用。页面来自转换副本，字体和分页可能变化；最多生成前20页，不调用模型。
            </small>
          </div>
        )}
      <div className="inline-tabs">
        <button
          className={tab === "content" ? "active" : ""}
          onClick={() => setTab("content")}
        >
          解析内容
        </button>
        <button
          className={tab === "scope" ? "active" : ""}
          onClick={() => setTab("scope")}
        >
          {onChange ? "目录与引用范围" : "来源目录"}
        </button>
      </div>
      <ErrorNote message={error} />
      {error && (
        <button
          className="button ghost"
          onClick={() => setRevision((value) => value + 1)}
        >
          重试读取
        </button>
      )}
      {safeImage.test(item.mime) && <ImagePreview item={item} />}
      {imageAsset && (
        <ImagePreview
          item={item}
          asset={imageAsset}
          representationId={reference.representation_id}
        />
      )}
      {loading && <Loading />}
      {!base && (
        <p className="notice">
          尚未生成解析表示；原件已保留，可下载。解析就绪后仍需手动发送。
        </p>
      )}
      {manifest && (
        <>
          {manifest.warnings.map((warning, index) => (
            <p className="notice" key={index}>
              {warning}
            </p>
          ))}
          {Object.keys(manifest.coverage).length > 0 && (
            <details>
              <summary>解析覆盖情况</summary>
              <ParsingCoverage
                coverage={manifest.coverage}
                complete={manifest.complete}
                status={manifest.status}
                pageCount={manifest.page_count}
              />
            </details>
          )}
          {manifest.assets.some((asset) => safeImage.test(asset.mime)) && (
            <div className="attachment-assets">
              {manifest.assets
                .filter((asset) => safeImage.test(asset.mime))
                .map((asset, index) => (
                  <button
                    className="button ghost"
                    key={asset.id}
                    onClick={() => setImageAsset(asset)}
                  >
                    页面 / 图像 {index + 1}
                  </button>
                ))}
            </div>
          )}
          {tab === "scope" && (
            <>
              {onChange && (
                <div className="attachment-range-grid">
                  {item.format === "pdf" && (
                    <label>
                      页码
                      <input
                        aria-label="附件页码范围"
                        placeholder="例如 1,3-5；留空为全部"
                        value={pageRange}
                        onChange={(event) => setPageRange(event.target.value)}
                      />
                    </label>
                  )}
                  {item.format === "pptx" && (
                    <label>
                      幻灯片
                      <input
                        aria-label="附件幻灯片范围"
                        placeholder="例如 1,3-5"
                        value={slideRange}
                        onChange={(event) => setSlideRange(event.target.value)}
                      />
                    </label>
                  )}
                  {item.format === "xlsx" && (
                    <>
                      <label>
                        工作表
                        <input
                          aria-label="附件工作表"
                          value={sheet}
                          onChange={(event) => setSheet(event.target.value)}
                        />
                      </label>
                      <label>
                        单元格范围
                        <input
                          aria-label="附件单元格范围"
                          placeholder="例如 A1:C20"
                          value={cellRange}
                          onChange={(event) => setCellRange(event.target.value)}
                        />
                      </label>
                    </>
                  )}
                  {item.format === "zip" && (
                    <label>
                      成员路径（每行一个）
                      <textarea
                        aria-label="归档成员范围"
                        rows={3}
                        value={members}
                        onChange={(event) => setMembers(event.target.value)}
                        placeholder="从下方清单选择或填写完整相对路径"
                      />
                    </label>
                  )}
                </div>
              )}
              <div className="attachment-directory">
                {manifest.segments.slice(0, visibleCount).map((segment) => (
                  <label
                    key={segment.id}
                    className="attachment-directory-entry"
                  >
                    {onChange && (
                      <input
                        type="checkbox"
                        checked={
                          item.format === "zip" &&
                          typeof (
                            segment.locator.zip_member ?? segment.locator.member
                          ) === "string"
                            ? members
                                .split(/\r?\n/)
                                .includes(
                                  String(
                                    segment.locator.zip_member ??
                                      segment.locator.member,
                                  ),
                                )
                            : (selection.selector.segment_ids?.includes(
                                segment.id,
                              ) ?? false)
                        }
                        onChange={(event) => {
                          const path =
                            segment.locator.zip_member ??
                            segment.locator.member;
                          if (
                            item.format === "zip" &&
                            typeof path === "string"
                          ) {
                            const paths = members
                              .split(/\r?\n/)
                              .filter(Boolean);
                            setMembers(
                              (event.target.checked
                                ? [...new Set([...paths, path])]
                                : paths.filter((value) => value !== path)
                              ).join("\n"),
                            );
                            return;
                          }
                          setSelection((previous) => ({
                            ...previous,
                            selector: {
                              ...previous.selector,
                              segment_ids: event.target.checked
                                ? [
                                    ...(previous.selector.segment_ids ?? []),
                                    segment.id,
                                  ]
                                : previous.selector.segment_ids?.filter(
                                    (id) => id !== segment.id,
                                  ),
                            },
                          }));
                        }}
                      />
                    )}
                    <span>
                      <strong>
                        {segment.label ?? locatorLabel(segment.locator)}
                      </strong>
                      <small>
                        {segment.kind} · {segment.text_length ?? "未知"} 字符
                      </small>
                    </span>
                  </label>
                ))}
              </div>
              {manifest.segments.length > visibleCount && (
                <button
                  className="button ghost"
                  onClick={() => setVisibleCount((value) => value + 100)}
                >
                  显示更多目录
                </button>
              )}
              {item.format === "zip" && onParseMembers && (
                <button
                  className="button secondary"
                  onClick={() => {
                    try {
                      const paths = parsedMembers();
                      if (!paths.length)
                        throw new Error("请先选择需要解析的归档成员");
                      void onParseMembers(paths).catch((cause: unknown) =>
                        setError(
                          cause instanceof Error
                            ? cause.message
                            : "成员解析安排失败",
                        ),
                      );
                    } catch (cause) {
                      setError(
                        cause instanceof Error ? cause.message : "成员范围无效",
                      );
                    }
                  }}
                >
                  解析所选成员
                </button>
              )}
            </>
          )}
          {tab === "content" && (
            <div className="attachment-content" aria-label="附件解析内容">
              {pages
                .flatMap((page) => page.segments)
                .map((segment, index) => (
                  <section key={segment.id + ":" + index}>
                    <strong>{locatorLabel(segment.locator)}</strong>
                    <pre>
                      {segment.text ||
                        "此片段无可用文字；可查看原件或页面图像。"}
                    </pre>
                  </section>
                ))}
              {cursor && (
                <button
                  className="button secondary"
                  disabled={nextBusy}
                  onClick={() => void loadMore()}
                >
                  {nextBusy ? "读取中…" : "读取后续内容"}
                </button>
              )}
              {cursor === null && pages.length > 0 && (
                <p className="muted">
                  当前所选范围已读取至末尾；这不是模型阅读回执。
                </p>
              )}
            </div>
          )}
        </>
      )}
      {onChange && (
        <div className="modal-actions">
          <button className="button secondary" onClick={onClose}>
            取消
          </button>
          <button className="button primary" onClick={apply}>
            使用所选范围
          </button>
        </div>
      )}
    </Modal>
  );
}
