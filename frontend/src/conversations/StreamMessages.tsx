import { DateText, Markdown } from "../components/ui";
export type StreamDraft = {
  attempt_id: string;
  step_id: string;
  sequence: number;
  state: string;
  content: string;
  author_name: string;
  created_at: number;
  updated_at: number;
  attempt_status: string;
  metrics: Record<string, number>;
  usage: Record<string, unknown>;
  error: string | null;
};
const labels: Record<string, string> = {
  queued: "排队中，尚未发送请求",
  connecting: "连接中",
  data: "等待正文",
  thinking: "思考中",
  content: "生成中",
  tool_pending: "正在准备工具调用",
  complete: "校验交付中",
  incomplete: "响应未完成",
  cancelled: "已取消",
  paused: "已暂停",
};
export function StreamMessages({ drafts }: { drafts: StreamDraft[] }) {
  return (
    <>
      {drafts.map((draft) => {
        const historical = draft.attempt_status !== "started";
        const bubble = (
          <>
            <div className="message-author">
              <span className="message-avatar">
                {draft.author_name.slice(0, 1)}
              </span>
              <strong>{draft.author_name}</strong>
              <time>
                <DateText value={draft.created_at} />
              </time>
            </div>
            <div
              className="message-bubble stream-bubble"
              aria-busy={!historical && draft.state !== "incomplete"}
            >
              <small className="stream-status" role="status">
                {labels[draft.state] ?? "生成中"} · 草稿
              </small>
              {/^\s*\[\[publish_draft:[a-f0-9-]+\]\]\s*$/.test(
                draft.content,
              ) ? (
                <span className="muted">正在确认正文…</span>
              ) : draft.content ? (
                <>
                  {draft.content.length > 32000 && (
                    <small className="muted">
                      正文较长，实时显示末尾 32000 字符；完整正文持续保存。
                    </small>
                  )}
                  <Markdown
                    content={
                      draft.content.length > 32000
                        ? draft.content.slice(-32000)
                        : draft.content
                    }
                  />
                </>
              ) : (
                <span className="muted">等待模型返回正文…</span>
              )}
              {draft.error && <p className="error-note">{draft.error}</p>}
            </div>
          </>
        );
        return (
          <div
            className="message-block from-agent"
            key={draft.attempt_id}
            data-stream-attempt={draft.attempt_id}
            data-sequence={draft.sequence}
          >
            {historical ? (
              <details className="stream-history">
                <summary>
                  {draft.author_name} ·{" "}
                  {draft.attempt_status === "tool_calls"
                    ? "工具轮草稿"
                    : "未完成草稿"}
                </summary>
                {bubble}
              </details>
            ) : (
              <article className="message" data-testid="stream-message">
                {bubble}
              </article>
            )}
          </div>
        );
      })}
    </>
  );
}
