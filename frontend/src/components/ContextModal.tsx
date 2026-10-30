import type { AgentConfig, ChannelSnapshot } from "../types";
import { useQuery } from "../hooks";
import { ErrorNote, Loading, Modal } from "./ui";
import { CapabilityOperations } from "../framework/CapabilityOperations";
import { InputManifest } from "../resources/InputManifest";
import type { Manifest } from "../resources/InputManifest";
import { useEffect, useRef } from "react";
import { useNavigation } from "../framework/NavigationContext";

export function ContextModal({
  runId,
  onClose,
}: {
  runId: string;
  onClose: () => void;
}) {
  const navigation = useNavigation();
  const initialNavigation = useRef(navigation?.revision);
  useEffect(() => {
    if (navigation && navigation.revision !== initialNavigation.current)
      onClose();
  }, [navigation?.revision, onClose]);
  const context = useQuery<{
    manifest: {
      title: string;
      manifest_hash: string;
      backgrounds: { title: string; revision_id: string }[];
      participants: {
        name: string;
        slot: string;
        agent_version_id: string;
        agent_config: AgentConfig;
        channel?: ChannelSnapshot | null;
      }[];
    };
    bound_input_ids: string[];
    attempts: {
      id: string;
      status: string;
      request: {
        context_manifest?: Manifest;
        unavailable_capabilities?: { id: string; reason: string }[];
        input_ids: string[];
        phase: string;
        messages: { role: string; content: string }[];
        context_sources?: Record<
          string,
          {
            id: string;
            kind: string;
            name: string;
            content?: string;
            version_id?: string;
          }
        >;
        tool_receipts?: {
          tool: string;
          status: string;
          result: {
            source_id?: string;
            complete?: boolean;
            start?: number;
            end?: number;
            total_chars?: number;
          };
        }[];
      };
    }[];
  }>(`/issue-runs/${runId}/context`);
  const value = context.data;
  return (
    <Modal title="本次运行的输入与配置" onClose={onClose} wide>
      {context.loading && <Loading />}
      <ErrorNote message={context.error} />
      {value && (
        <>
          <div className="notice">
            清单在启动时固定；上游成果在就绪时一次性绑定。这里只展示实际记录。
          </div>
          <div className="text-section">
            <h3>角色版本</h3>
            {value.manifest.participants.map((p) => (
              <p key={p.slot}>
                {p.name} <code>{p.agent_version_id.slice(0, 12)}</code>
                {p.channel && (
                  <small className="preview-channel">
                    {p.channel.name} · v{p.channel.revision} ·{" "}
                    {p.agent_config.model.model}
                  </small>
                )}
              </p>
            ))}
          </div>
          <div className="text-section">
            <h3>背景快照</h3>
            {value.manifest.backgrounds.length ? (
              value.manifest.backgrounds.map((item) => (
                <p key={item.revision_id}>
                  {item.title} <code>{item.revision_id.slice(0, 12)}</code>
                </p>
              ))
            ) : (
              <p>无父级背景</p>
            )}
          </div>
          <CapabilityOperations runId={runId} active={false} />
          {value.attempts.map((a) => (
            <section key={a.id}>
              <small>
                调用 {a.id.slice(0, 8)} · {a.status}
              </small>
              <InputManifest
                manifest={a.request.context_manifest}
                unavailable={a.request.unavailable_capabilities}
              />
            </section>
          ))}
          <div className="text-section">
            <h3>绑定的成果 ID</h3>
            {value.bound_input_ids.length ? (
              value.bound_input_ids.map((id) => (
                <p key={id}>
                  <code>{id}</code>
                </p>
              ))
            ) : (
              <p>未绑定上游或手动选入成果</p>
            )}
          </div>
          <details className="advanced">
            <summary>Skill 加载记录</summary>
            {value.attempts.map((a) => (
              <section key={a.id} className="memory-entry">
                <small>
                  调用 {a.id.slice(0, 8)} · {a.status}
                </small>
                {Object.values(a.request.context_sources ?? {})
                  .filter((s) => s.kind.startsWith("skill"))
                  .map((s) => {
                    const reads = (a.request.tool_receipts ?? []).filter(
                      (r) =>
                        r.tool === "workbench_read_context" &&
                        r.status === "applied" &&
                        r.result.source_id === s.id,
                    );
                    const inline =
                      !!s.content &&
                      a.request.messages.some(
                        (m) =>
                          typeof m.content === "string" &&
                          m.content.includes(s.content!),
                      );
                    return (
                      <p key={s.id}>
                        {s.name} ·{" "}
                        {inline
                          ? "已加载入口"
                          : reads.length
                            ? "已按需读取 " + reads.length + " 页"
                            : "已绑定，可按需读取"}
                      </p>
                    );
                  })}
              </section>
            ))}
          </details>
          <details className="advanced">
            <summary>实际模型请求与阶段输入审计</summary>
            <pre className="json-view">
              {JSON.stringify(value.attempts, null, 2)}
            </pre>
          </details>
        </>
      )}
    </Modal>
  );
}
